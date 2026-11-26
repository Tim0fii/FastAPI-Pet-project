# ADR 0003: Order creation as a choreographed saga with a transactional outbox

* Status: accepted
* Date: 2026-11-26

## Context

Creating an order touches two services that own their data: orders (the order) and
catalog (stock). A distributed transaction (2PC) is not available across databases and
brokers, and would couple availability of both services.

## Decision

Implement a **choreography saga**:

1. `POST /orders` validates products via catalog's HTTP API, stores the order as `PENDING`
   and an `OrderCreated` event in the **outbox table in the same DB transaction**, then
   returns `201` immediately.
2. catalog consumes `OrderCreated`, locks the product rows (`FOR UPDATE`, sorted by id),
   reserves **all lines or none**, and records `StockReserved` or `StockRejected` in its own
   outbox (same transaction as the reservation).
3. orders consumes the result and moves the order `PENDING → CONFIRMED | CANCELLED`
   (only from `PENDING`), emitting `OrderStatusChanged`.
4. notifications consumes `OrderStatusChanged` and records the (simulated) email.

Building blocks (`libs/shop-common`):

* **Outbox relay** — background task polling unpublished rows with
  `FOR UPDATE SKIP LOCKED` (safe with many replicas), publishing in creation order,
  recording attempts/errors.
* **Idempotent consumer** — `INSERT INTO processed_events(event_id) ON CONFLICT DO NOTHING`
  in the same transaction as the handler; a duplicate is acknowledged and skipped.
* **Retries / DLQ** — handler exceptions roll the transaction back and leave the message in
  the queue with exponential visibility backoff; after 5 attempts SQS moves it to the DLQ.

Why choreography rather than an orchestrator: there are only two decision steps and no
compensation chain yet (reservation is all-or-nothing, so a rejection needs no undo).
Step Functions (listed as an extension) becomes attractive when payment and shipping
steps add compensations.

## Consequences

* (+) No dual-write bugs: an event exists iff its business change committed.
* (+) Exactly-once *effects* on top of at-least-once delivery.
* (+) orders stays available even if catalog's consumer is down; orders stay `PENDING`
  and complete when it recovers.
* (−) Eventual consistency: clients poll `GET /orders/{id}` (or read notifications).
* (−) The flow is spread over services; mitigated by end-to-end tracing (one trace across
  HTTP and SQS hops) and e2e tests for the happy, rejection and duplicate paths.
* (−) The outbox relay adds up to `OUTBOX_POLL_INTERVAL` (0.5 s) latency per hop.
