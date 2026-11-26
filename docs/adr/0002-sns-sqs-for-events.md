# ADR 0002: Amazon SNS + SQS for asynchronous events

* Status: accepted
* Date: 2026-11-26

## Context

The order flow needs asynchronous, decoupled communication between services, with
retries, dead-lettering and a local development story. Options considered:

| Option | Notes |
|---|---|
| **SNS topics + SQS queue per consumer** | Fully managed, pay-per-use, native DLQ/redrive, filter policies, runs in LocalStack |
| Amazon MSK (Kafka) | Ordered log + replay, but a cluster to size and pay for 24/7; overkill for this volume |
| Amazon MQ (RabbitMQ) | Familiar AMQP semantics but brokers to operate; weaker AWS-native integration |
| EventBridge | Great routing/schema registry, but consumers still need SQS for buffering/DLQ, and local emulation is weaker |

## Decision

* One SNS topic per event stream (`order-events`, `stock-events`), encrypted with a KMS key.
* One SQS queue **per consumer** subscribed with raw delivery and a filter policy on the
  `event_type` message attribute; each queue has its own DLQ (`maxReceiveCount = 5`).
* Message body is a versionable JSON `EventEnvelope` (`event_id`, `event_type`,
  `occurred_at`, `producer`, `payload`); W3C trace context and `request_id` travel as
  message attributes.
* LocalStack provides SNS/SQS locally and in tests; `docker/localstack/init-aws.sh` mirrors
  the Terraform topology.

## Consequences

* (+) Adding a consumer = new queue + subscription, producers are untouched (fan-out).
* (+) Built-in retries with visibility timeout, DLQ, CloudWatch metrics for alarms.
* (−) At-least-once delivery and no global ordering → consumers must be idempotent
  (`processed_events` keyed by `event_id`) and tolerate out-of-order events.
* (−) No replay of old events (unlike Kafka). Acceptable: services persist state; the
  outbox table doubles as an audit log of what was published.
