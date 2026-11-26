# Architecture

## System overview

```mermaid
flowchart LR
    client([Client]) --> gw["API Gateway<br/>nginx locally / ALB + WAF in AWS"]

    gw -- "/auth/*, /users/*" --> users
    gw -- "/products*" --> catalog
    gw -- "/orders*" --> orders
    gw -- "/notifications*" --> notifications

    subgraph services[" "]
        users["users-service<br/>register, login (JWT), profile"]
        catalog["catalog-service<br/>products, stock, reservations"]
        orders["orders-service<br/>orders, saga state"]
        notifications["notifications-service<br/>notification log"]
    end

    users --- users_db[(users_db)]
    catalog --- catalog_db[(catalog_db)]
    orders --- orders_db[(orders_db)]
    notifications --- notifications_db[(notifications_db)]

    orders -- "HTTP: GET /products/{id}<br/>(price & name snapshot)" --> catalog

    orders -. "OrderCreated<br/>OrderStatusChanged" .-> order_events{{"SNS: order-events"}}
    catalog -. "StockReserved<br/>StockRejected" .-> stock_events{{"SNS: stock-events"}}

    order_events -. "filter: OrderCreated" .-> q1[["SQS catalog-order-events (+DLQ)"]] -.-> catalog
    stock_events -. "filter: StockReserved, StockRejected" .-> q2[["SQS orders-stock-events (+DLQ)"]] -.-> orders
    order_events -. "filter: OrderStatusChanged" .-> q3[["SQS notifications-order-events (+DLQ)"]] -.-> notifications
```

Rules:

* **No service touches another service's database.** Cross-service data flows only
  through HTTP APIs (orders → catalog) or events.
* JWTs are issued by `users` and verified locally by every service with a shared HMAC
  secret from Secrets Manager (`JWT_SECRET`); no per-request call to `users`.
* Every service exposes `/health` (liveness), `/ready` (DB check) and `/metrics`
  (Prometheus); errors are RFC 7807 `application/problem+json`; lists are paginated with
  `limit`/`offset`.

## Order saga (choreography)

```mermaid
sequenceDiagram
    autonumber
    actor C as Client
    participant O as orders
    participant OB as orders outbox
    participant SNS as SNS / SQS
    participant CA as catalog
    participant N as notifications

    C->>O: POST /orders {items}
    O->>CA: GET /products/{id} (validate, snapshot price)
    O->>O: tx: INSERT order (PENDING) + items + outbox(OrderCreated)
    O-->>C: 201 {status: PENDING}
    OB->>SNS: publish OrderCreated (relay)
    SNS->>CA: OrderCreated
    CA->>CA: tx: processed_events(event_id) + lock rows + reserve all-or-nothing + outbox(StockReserved | StockRejected)
    CA->>SNS: StockReserved / StockRejected (relay)
    SNS->>O: StockReserved / StockRejected
    O->>O: tx: processed_events + PENDING→CONFIRMED / CANCELLED + outbox(OrderStatusChanged)
    O->>SNS: OrderStatusChanged (relay)
    SNS->>N: OrderStatusChanged
    N->>N: tx: processed_events + INSERT notification ("email" = log line)
    C->>O: GET /orders/{id} → CONFIRMED / CANCELLED
    C->>N: GET /notifications
```

Reliability building blocks (in `libs/shop-common`):

| Concern | Mechanism |
|---|---|
| Lost events after a DB commit (dual write) | **Transactional outbox** (`outbox` table written in the business transaction, `OutboxRelay` publishes with `SELECT … FOR UPDATE SKIP LOCKED`) |
| Duplicate delivery (SNS/SQS are at-least-once) | **Idempotent consumers**: `processed_events(event_id PK)` inserted with `ON CONFLICT DO NOTHING` in the *same* transaction as the side effects |
| Transient failures | Message is not deleted; visibility timeout set with exponential backoff (2s, 4s, 8s … ≤ 15 min) |
| Poison messages | SQS redrive to a per-queue **DLQ** after `maxReceiveCount` (5 in AWS); CloudWatch alarm on DLQ depth |
| Overselling under concurrency | Product rows locked `FOR UPDATE` in id order (no deadlocks), `CHECK (stock >= 0)` |
| Out-of-order / late events | Orders only transition from `PENDING`; anything else is logged and ignored |

## Observability

* JSON logs (structlog) with `service`, `request_id`, `trace_id`, `span_id` on every line.
* `X-Request-ID` is accepted/generated at the edge, returned on every response, forwarded
  on HTTP calls and carried through SNS/SQS message attributes.
* OpenTelemetry: FastAPI, httpx and SQLAlchemy are instrumented; the W3C `traceparent` is
  injected into the outbox row and restored by the consumer, so one trace covers
  `POST /orders → catalog HTTP → consume OrderCreated → consume StockReserved → consume
  OrderStatusChanged`. Locally exported to **Jaeger** (<http://localhost:16686>), in AWS to
  an **ADOT collector sidecar → X-Ray**.
* Prometheus metrics at `/metrics` (`prometheus-fastapi-instrumentator`).

## AWS deployment

```mermaid
flowchart TB
    internet([Internet]) --> waf[WAF<br/>login rate limit + AWS common rules] --> alb

    subgraph vpc["VPC (2 AZs)"]
        subgraph public["Public subnets"]
            alb[Application Load Balancer<br/>path-based routing]
            nat[NAT Gateway]
        end
        subgraph private["Private subnets"]
            subgraph ecs["ECS Fargate cluster"]
                u[users tasks]
                c[catalog tasks]
                o[orders tasks]
                n[notifications tasks]
                ops[db-bootstrap / migration<br/>one-off tasks]
            end
            rds[("RDS PostgreSQL 16<br/>4 databases, 4 roles")]
        end
    end

    alb --> u & c & o & n
    o -- "Cloud Map: catalog.shop-env.local" --> c
    u & c & o & n & ops --> rds
    ecs -- "via NAT" --> aws["SNS (KMS) · SQS + DLQ · Secrets Manager<br/>ECR · CloudWatch Logs · X-Ray"]
    cw[CloudWatch alarms<br/>5xx · p95 latency · DLQ depth] --> alerts{{SNS alerts}}

    gh[GitHub Actions] -- "OIDC → STS" --> iam[IAM deploy roles]
```

* Each service is an ECS service with CPU target-tracking autoscaling, deployment circuit
  breaker (auto-rollback), Cloud Map DNS name, its own security group, its own task role
  (only the topics it publishes to / queues it consumes) and execution role (only its own
  two secrets).
* One RDS instance hosts four databases; the `db-bootstrap` task creates a login role per
  service that can connect **only** to its own database (`REVOKE ALL … FROM PUBLIC`).
* Secrets (DB passwords, JWT key) are generated by Terraform into Secrets Manager; the RDS
  master password is managed by RDS itself. Nothing secret is in the repository or in
  GitHub.

## Repository layout

```
services/{users,catalog,orders,notifications}/
    app/            FastAPI application (strict mypy, >= 80% coverage)
    migrations/     Alembic (one history per service)
    tests/          integration tests: testcontainers Postgres + LocalStack
libs/shop-common/   shared: config, logging, errors, auth, DB, outbox, SQS consumer, telemetry
tests/e2e/          end-to-end scenarios against `docker compose`
docker/             Dockerfile, nginx gateway, LocalStack init script
infra/terraform/    bootstrap (state, ECR, OIDC) + envs/{staging,production} + modules
.github/workflows/  CI (lint, tests, scans, e2e) and CD (ECR → staging → production)
docs/               this file, ADRs, demo GIF
```
