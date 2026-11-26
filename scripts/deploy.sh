#!/usr/bin/env bash
# Roll out a new image tag to an environment on ECS.
#
#   scripts/deploy.sh <deploy-config.json> <ecr-registry> <image-tag>
#
# deploy-config.json is `terraform output -json deploy_config` of the environment.
# Order of operations (each step must succeed before the next starts):
#   1. db-bootstrap task  - ensure per-service databases/roles exist (idempotent)
#   2. per service: register a task-definition revision with the new image and run
#      `alembic upgrade head` as a one-off task from it
#   3. update every ECS service to the new revision and wait until stable
#      (the deployment circuit breaker rolls back automatically on failure)
set -euo pipefail

CONFIG=${1:?deploy config json}
REGISTRY=${2:?ecr registry}
TAG=${3:?image tag}
REPO_PREFIX=${REPO_PREFIX:-shop}

CLUSTER=$(jq -r .cluster_name "$CONFIG")
SUBNETS=$(jq -r '.private_subnet_ids | join(",")' "$CONFIG")
SERVICES=$(jq -r '.services | keys[]' "$CONFIG")

log() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

# register_revision <family> <image>  -> prints new task definition ARN
register_revision() {
  local family=$1 image=$2
  aws ecs describe-task-definition --task-definition "$family" --query taskDefinition --output json \
    | jq --arg img "$image" '
        .containerDefinitions |= map(if .name == "app" then .image = $img else . end)
        | del(.taskDefinitionArn, .revision, .status, .requiresAttributes, .compatibilities,
              .registeredAt, .registeredBy, .deregisteredAt)' \
    > /tmp/taskdef.json
  aws ecs register-task-definition --cli-input-json file:///tmp/taskdef.json \
    --query taskDefinition.taskDefinitionArn --output text
}

# run_one_off <task-def-arn> <security-group> [command-json]  -> fails unless exit code 0
run_one_off() {
  local taskdef=$1 sg=$2 command=${3:-}
  local overrides='{}'
  if [[ -n "$command" ]]; then
    overrides=$(jq -nc --argjson cmd "$command" '{containerOverrides: [{name: "app", command: $cmd}]}')
  fi
  local task
  task=$(aws ecs run-task --cluster "$CLUSTER" --launch-type FARGATE --task-definition "$taskdef" \
    --network-configuration "awsvpcConfiguration={subnets=[$SUBNETS],securityGroups=[$sg],assignPublicIp=DISABLED}" \
    --overrides "$overrides" --started-by "github-deploy" \
    --query 'tasks[0].taskArn' --output text)
  echo "task: $task"
  aws ecs wait tasks-stopped --cluster "$CLUSTER" --tasks "$task"
  local code reason
  code=$(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$task" \
    --query 'tasks[0].containers[?name==`app`].exitCode | [0]' --output text)
  reason=$(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$task" \
    --query 'tasks[0].stoppedReason' --output text)
  if [[ "$code" != "0" ]]; then
    echo "one-off task failed: exit=$code reason=$reason" >&2
    return 1
  fi
}

log "Deploying tag $TAG to cluster $CLUSTER"

log "1/3 Database bootstrap"
bootstrap_def=$(register_revision "$(jq -r .db_bootstrap.task_family "$CONFIG")" "$REGISTRY/$REPO_PREFIX/users:$TAG")
run_one_off "$bootstrap_def" "$(jq -r .db_bootstrap.security_group_id "$CONFIG")"

declare -A NEW_DEFS
log "2/3 Migrations"
for svc in $SERVICES; do
  family=$(jq -r --arg s "$svc" '.services[$s].task_family' "$CONFIG")
  sg=$(jq -r --arg s "$svc" '.services[$s].security_group_id' "$CONFIG")
  NEW_DEFS[$svc]=$(register_revision "$family" "$REGISTRY/$REPO_PREFIX/$svc:$TAG")
  echo "$svc -> ${NEW_DEFS[$svc]}"
  run_one_off "${NEW_DEFS[$svc]}" "$sg" '["alembic","upgrade","head"]'
done

log "3/3 Rolling update"
for svc in $SERVICES; do
  name=$(jq -r --arg s "$svc" '.services[$s].service_name' "$CONFIG")
  aws ecs update-service --cluster "$CLUSTER" --service "$name" \
    --task-definition "${NEW_DEFS[$svc]}" --query 'service.serviceName' --output text
done
# shellcheck disable=SC2046
aws ecs wait services-stable --cluster "$CLUSTER" --services $(jq -r '[.services[].service_name] | join(" ")' "$CONFIG")
log "Deployed $TAG"
