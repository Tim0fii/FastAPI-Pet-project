# ADR 0004: ECS on Fargate rather than EKS

* Status: accepted
* Date: 2026-11-26

## Context

Four small stateless HTTP services plus one-off tasks (DB bootstrap, migrations) need to
run in AWS with autoscaling, rolling deploys and per-service IAM.

## Decision

Use **Amazon ECS with the Fargate launch type**: one ECS service per microservice behind
an ALB, Cloud Map for service-to-service DNS, task roles for IAM, deployment circuit
breaker for automatic rollback, and `ecs run-task` for migrations before each rollout.

## Alternatives

* **EKS** — the industry standard for large platforms (Helm, operators, service mesh), but
  costs ~$73/month per cluster before any workload, needs node/add-on upgrades, an ingress
  controller, IRSA/Pod Identity, and much more Terraform. None of its strengths are needed
  for four services. Listed as an extension in the task.
* **ECS on EC2** — cheaper at steady high utilisation but brings AMI patching and capacity
  management.
* **App Runner / Lambda** — less control over networking, sidecars (ADOT) and long-running
  SQS consumers inside the service process.

## Consequences

* (+) No control plane fee, no nodes to patch, per-task isolation, IAM per service.
* (+) Small Terraform surface (`modules/ecs-service`), simple CI deploy (`scripts/deploy.sh`).
* (−) Fargate costs more per vCPU than well-packed EC2 nodes; no DaemonSets — the OTel
  collector runs as a sidecar per task.
* (−) Less portable than Kubernetes manifests; the container images themselves stay
  portable.
