#!/usr/bin/env bash
# Runs inside LocalStack once it is ready (mounted into /etc/localstack/init/ready.d).
# Mirrors the SNS/SQS topology that Terraform creates in AWS (infra/terraform/modules/messaging).
set -euo pipefail

REGION="${AWS_DEFAULT_REGION:-us-east-1}"
MAX_RECEIVE_COUNT="${MAX_RECEIVE_COUNT:-5}"

create_topic() {
  awslocal sns create-topic --name "$1" --region "$REGION" --query TopicArn --output text
}

# create_queue <queue-name> <topic-arn> <filter-policy-json>
create_queue() {
  local name="$1" topic_arn="$2" filter="$3"
  local dlq_url dlq_arn url arn
  dlq_url=$(awslocal sqs create-queue --queue-name "${name}-dlq" --region "$REGION" \
    --attributes MessageRetentionPeriod=1209600 --query QueueUrl --output text)
  dlq_arn=$(awslocal sqs get-queue-attributes --queue-url "$dlq_url" --region "$REGION" \
    --attribute-names QueueArn --query Attributes.QueueArn --output text)
  url=$(awslocal sqs create-queue --queue-name "$name" --region "$REGION" --attributes \
    "{\"VisibilityTimeout\":\"30\",\"RedrivePolicy\":\"{\\\"deadLetterTargetArn\\\":\\\"${dlq_arn}\\\",\\\"maxReceiveCount\\\":\\\"${MAX_RECEIVE_COUNT}\\\"}\"}" \
    --query QueueUrl --output text)
  arn=$(awslocal sqs get-queue-attributes --queue-url "$url" --region "$REGION" \
    --attribute-names QueueArn --query Attributes.QueueArn --output text)
  awslocal sns subscribe --region "$REGION" --topic-arn "$topic_arn" --protocol sqs \
    --notification-endpoint "$arn" \
    --attributes "{\"RawMessageDelivery\":\"true\",\"FilterPolicy\":\"$(echo "$filter" | sed 's/"/\\"/g')\"}" >/dev/null
  echo "queue ${name} <- ${topic_arn} filter=${filter} (dlq ${name}-dlq)"
}

ORDER_EVENTS=$(create_topic order-events)
STOCK_EVENTS=$(create_topic stock-events)

create_queue catalog-order-events       "$ORDER_EVENTS" '{"event_type":["OrderCreated"]}'
create_queue orders-stock-events        "$STOCK_EVENTS" '{"event_type":["StockReserved","StockRejected"]}'
create_queue notifications-order-events "$ORDER_EVENTS" '{"event_type":["OrderStatusChanged"]}'

echo "LocalStack messaging topology ready"
