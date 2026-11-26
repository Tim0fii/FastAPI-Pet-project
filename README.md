# FastAPI Shop — microservices on AWS

[![CI](https://github.com/Tim0fii/fastapi-shop-microservices/actions/workflows/ci.yml/badge.svg)](https://github.com/Tim0fii/fastapi-shop-microservices/actions/workflows/ci.yml)

A small online shop built from four **FastAPI** microservices, each with its **own
PostgreSQL database**, talking over **HTTP and events (SNS/SQS)**. Order placement is a
**saga** with a transactional outbox, idempotent consumers, retries and dead-letter
queues. Everything runs locally with one command (Docker Compose + LocalStack + Jaeger)
and is deployed to **AWS ECS Fargate** with **Terraform** and **GitHub Actions** (OIDC, no
long-lived keys).

![Order saga demo: order → stock reservation → confirmation → notification](docs/demo.gif)

| Service | Responsibility | Endpoints | Owns |
|---|---|---|---|
| **users** | registration, login (JWT), profile | `POST /auth/register`, `POST /auth/login`, `GET /users/me` | users, Argon2id password hashes |
| **catalog** | products and stock | `GET /products`, `GET /products/{id}`, `POST /products` (admin), `PATCH /products/{id}` (admin) | products, stock, reservations |
| **orders** | orders and their status | `POST /orders`, `GET /orders/{id}`, `GET /orders?user_id=` | orders, items, statuses |
| **notifications** | customer notifications | `GET /notifications?user_id=` | sent-notification log |

Every service also has `/health`, `/ready` (checks its DB), `/metrics` and OpenAPI docs at
`/docs`.

➡️ **Architecture, saga sequence diagram and AWS diagram: [docs/architecture.md](docs/architecture.md)**
➡️ **Decisions: [docs/adr/](docs/adr/)** — [separate DBs](docs/adr/0001-database-per-service.md),
[why SNS/SQS](docs/adr/0002-sns-sqs-for-events.md), [the saga](docs/adr/0003-order-saga.md),
[Fargate vs EKS](docs/adr/0004-ecs-fargate-over-eks.md),
[shared library](docs/adr/0005-shared-library.md), [rate limiting](docs/adr/0006-rate-limiting.md)

---

## Tech stack

| Area | Choice |
|---|---|
| Language / framework | Python 3.12, FastAPI 0.165, Pydantic 2.14 (+ pydantic-settings) |
| Data | PostgreSQL 16, SQLAlchemy 2.1 (async, asyncpg), Alembic per service |
| Messaging | Amazon SNS + SQS (+ DLQ); LocalStack 4.12 locally and in tests |
| HTTP between services | httpx (request id + trace context propagated) |
| Auth | JWT (HS256) issued by users, verified by every service; Argon2id passwords |
| Observability | structlog JSON logs with `request_id`/`trace_id`, OpenTelemetry → Jaeger (local) / X-Ray (AWS), Prometheus metrics |
| Tooling | uv workspace, ruff, mypy `--strict`, pytest + testcontainers, coverage ≥ 80 % |
| Infra | Terraform 1.17 (AWS provider 6.x): VPC, ECS Fargate, ALB + WAF, RDS, SNS/SQS, ECR, Secrets Manager, CloudWatch |
| CI/CD | GitHub Actions: lint, tests, image build + Trivy, gitleaks, pip-audit, e2e; ECR push → staging → approved production |

## Quick start (local)

Prerequisites: **Docker** (with Compose v2), **GNU make**, **[uv](https://docs.astral.sh/uv/)** ≥ 0.11 (only needed for tests/lint).

```bash
git clone https://github.com/Tim0fii/fastapi-shop-microservices.git
```

```bash
cd fastapi-shop-microservices
```

```bash
make up
```

`make up` creates `.env` from `.env.example`, builds the four images, starts 4× Postgres,
LocalStack (topics/queues/DLQs are created by `docker/localstack/init-aws.sh`), Jaeger,
runs the Alembic migrations as one-off containers, starts the services and the nginx
gateway, and waits until everything is healthy.

| URL | What |
|---|---|
| <http://localhost:8080> | API gateway (same path routing as the AWS ALB) |
| <http://localhost:16686> | Jaeger UI: follow one order across services and queues |

Then watch the whole saga (this is what the GIF above shows):

```bash
make demo
```

### Try it by hand

`admin@example.com` gets the admin role on registration (`ADMIN_EMAILS` in `.env`).

```bash
G=http://localhost:8080
curl -s -XPOST $G/auth/register -H 'content-type: application/json' \
  -d '{"email":"admin@example.com","password":"admin-password-123","full_name":"Admin"}'
TOKEN=$(curl -s -XPOST $G/auth/login -H 'content-type: application/json' \
  -d '{"email":"admin@example.com","password":"admin-password-123"}' | jq -r .access_token)
PRODUCT=$(curl -s -XPOST $G/products -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"sku":"KB-1","name":"Keyboard","price":"49.90","stock":3}' | jq -r .id)
ORDER=$(curl -s -XPOST $G/orders -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d "{\"items\":[{\"product_id\":\"$PRODUCT\",\"quantity\":1}]}" | jq -r .id)
sleep 2
curl -s $G/orders/$ORDER -H "authorization: Bearer $TOKEN" | jq .status       # "CONFIRMED"
curl -s $G/notifications -H "authorization: Bearer $TOKEN" | jq '.items[0].subject'
```

### Make targets

| Command | Does |
|---|---|
| `make up` / `make down` | start everything / stop and delete volumes |
| `make migrate` | run Alembic `upgrade head` for every service against the compose databases |
| `make test` | shared-library tests + every service's integration tests with the 80 % coverage gate |
| `make test-orders` | one service only |
| `make e2e` | fresh stack + end-to-end scenarios |
| `make lint` | ruff (lint + format check) + `mypy --strict` |
| `make audit` | pip-audit of the locked dependencies |
| `make tf-validate` | `terraform validate` of all roots |
| `make demo` | scripted order → notification walkthrough |
| `make logs` | follow service logs |

## Tests

```bash
make install
```

```bash
make test
```

* **Integration tests per service** (`services/*/tests`) run against **real PostgreSQL 16
  and LocalStack started by testcontainers** (no SQLite, no mocks of the broker). They call
  the app with `httpx.AsyncClient`, run with the outbox relay and SQS consumer active, and
  check the Alembic history: `upgrade head` on an empty DB → `downgrade base` → `upgrade
  head` again, single head.
* Saga steps are tested both directly (handlers) and through LocalStack (publish to SNS →
  consumer → outbox relay → event observed on SNS), including duplicate delivery,
  concurrent orders racing for the last items, and a poison message ending in the DLQ.
* **End-to-end** (`tests/e2e`, `make e2e`) run against the full compose stack:
  register → login → create product → order → `CONFIRMED` → notification; an order for
  more than the stock → `CANCELLED`; the same event delivered twice → one notification.
* Coverage of every `services/*/app` is ≥ 80 % (currently ~97 %); CI prints the report in the
  job summary and uploads `coverage.xml`.

> Docker Hub rate limits? Point testcontainers at a mirror:
> `TEST_POSTGRES_IMAGE=mirror.gcr.io/library/postgres:16-alpine TEST_LOCALSTACK_IMAGE=mirror.gcr.io/localstack/localstack:4.12 make test`.
> Compose images can be overridden the same way (`POSTGRES_IMAGE`, `LOCALSTACK_IMAGE`, `JAEGER_IMAGE`, `NGINX_IMAGE`).

## Configuration

All settings are environment variables read by `pydantic-settings`
(`libs/shop-common/src/shop_common/config.py` + each `services/*/app/config.py`).
Secrets are **never** committed: locally they come from `.env` (git-ignored), in AWS from
Secrets Manager via the ECS task definition.

| Variable | Used by | Meaning |
|---|---|---|
| `JWT_SECRET` | all | HMAC key (≥ 32 chars; the app refuses to start otherwise) |
| `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_SSL` | all | the service's own database |
| `AWS_REGION`, `AWS_ENDPOINT_URL` | catalog, orders, notifications | `AWS_ENDPOINT_URL` points at LocalStack locally, unset in AWS |
| `*_TOPIC_ARN`, `*_QUEUE_URL` | catalog, orders, notifications | topics they publish to / queues they consume |
| `CATALOG_URL` | orders | base URL of catalog-service |
| `ADMIN_EMAILS` | users | JSON list of emails that get the admin role |
| `LOGIN_RATE_LIMIT`, `LOGIN_RATE_WINDOW_SECONDS` | users | login attempts per IP and per email (default 5 / 60 s) |
| `MAX_BODY_BYTES` | all | request body limit (default 1 MiB → 413) |
| `OTEL_ENABLED`, `OTEL_EXPORTER_OTLP_ENDPOINT` | all | tracing export |
| `CONSUMER_ENABLED`, `OUTBOX_RELAY_ENABLED` | all | background workers on/off |

## Deploy to AWS

Everything is Terraform; nothing is clicked in the console. Layout:

```
infra/terraform/
  bootstrap/            one-time per account: state bucket, ECR repos, GitHub OIDC provider + roles
  envs/staging/         environment roots (S3 backend, native S3 locking)
  envs/production/
  modules/              network, database, messaging, secrets, alb, ecs-service, monitoring, stack
```

### 1. Bootstrap the account (once, from your machine)

Needs admin credentials for the target account and Terraform ≥ 1.10.

```bash
terraform -chdir=infra/terraform/bootstrap init
```

```bash
terraform -chdir=infra/terraform/bootstrap apply -var github_repository=Tim0fii/fastapi-shop-microservices
```

Note the outputs: `state_bucket`, `ci_role_arn`, `deploy_role_arns`, `ecr_registry`.
(The bootstrap state is local; keep `terraform.tfstate` safe or migrate it into the bucket.)

### 2. Configure the GitHub repository

Create the environments and make **production** require a reviewer (this is the manual
approval gate). Replace `<YOUR_GITHUB_USER_ID>` with `gh api user -q .id`.

```bash
gh api -X PUT repos/Tim0fii/fastapi-shop-microservices/environments/staging
```

```bash
gh api -X PUT repos/Tim0fii/fastapi-shop-microservices/environments/production \
  --input - <<< '{"reviewers":[{"type":"User","id":<YOUR_GITHUB_USER_ID>}]}'
```

Repository variables (not secrets — there are no AWS keys anywhere):

```bash
gh variable set AWS_REGION --body eu-central-1
```

```bash
gh variable set AWS_CI_ROLE_ARN --body "<ci_role_arn>"
```

```bash
gh variable set TF_STATE_BUCKET --body "<state_bucket>"
```

```bash
gh variable set ADMIN_EMAILS --body '["you@example.com"]'
```

Environment-scoped deploy roles:

```bash
gh variable set AWS_DEPLOY_ROLE_ARN --env staging --body "<deploy_role_arns.staging>"
```

```bash
gh variable set AWS_DEPLOY_ROLE_ARN --env production --body "<deploy_role_arns.production>"
```

Optional: `ALERT_EMAILS` (JSON list) for CloudWatch alarm notifications.

### 3. Ship it

Merge to `main`. The pipeline is:

1. **CI** (every PR and push): ruff, mypy strict, unit + integration tests per service with
   coverage gate, Docker builds + Trivy image scan, gitleaks, pip-audit, Trivy IaC scan,
   `terraform fmt/validate`, full docker-compose e2e.
2. **CD** (after CI is green on `main`): build and push images to ECR tagged with the commit
   SHA → **staging**: `terraform apply`, then `scripts/deploy.sh`:
   1. `db-bootstrap` one-off task (databases + per-service roles; idempotent),
   2. per service: register a task definition with the new image and run
      `alembic upgrade head` as a **separate one-off task** — the rollout stops if it fails,
   3. update the ECS services and wait until stable (circuit breaker rolls back on failure),
   4. smoke test through the ALB.
3. **Production**: the same job, after a reviewer approves the `production` environment.

On the very first apply the ECS services are created before the databases are
bootstrapped and migrated, so their first tasks fail health checks until step 2 of the
deploy script finishes a minute later; later deploys always migrate first.

The ALB URL is printed by the deploy job (`terraform -chdir=infra/terraform/envs/staging output alb_dns_name`).
Pass `certificate_arn` (ACM) to serve HTTPS with an HTTP→HTTPS redirect.

### What gets created per environment

VPC across 2 AZs (public + private subnets, NAT; one NAT in staging, one per AZ in
production), ECS cluster with Container Insights, one Fargate service per microservice
(CPU target-tracking autoscaling, circuit breaker, Cloud Map DNS, ADOT sidecar → X-Ray),
ALB with path-based rules (`/auth/*`, `/users/*` → users, `/products*` → catalog, `/orders*` →
orders, `/notifications*` → notifications) and WAF (login rate limit + AWS common rules),
RDS PostgreSQL 16 (encrypted, TLS enforced, Multi-AZ in production) with four databases,
SNS topics (KMS) + SQS queue per consumer + DLQs, Secrets Manager secrets, CloudWatch log
groups and alarms (ALB/target 5xx, p95 latency per service, any message in a DLQ).

IAM is least-privilege per task: each service's task role may only publish to its own
topics and consume its own queue, and its execution role may only read its own two
secrets. `*` remains only where AWS has no resource-level permissions (X-Ray,
`ecr:GetAuthorizationToken`, ECS Exec channels); each is commented in the code.

Rough staging cost: ~$95–120/month while running (NAT gateway, ALB, WAF, RDS t4g.micro,
4×Fargate 0.5 vCPU). `terraform destroy` the environment when not in use.

## Security notes

* No secrets in the repo: `.env` is git-ignored, `gitleaks` runs on the whole history in CI.
* Passwords hashed with Argon2id; login rate limited per IP and per email; constant-time
  behaviour for unknown accounts; no account enumeration in error messages.
* Strict input validation (Pydantic, `extra="forbid"`), 1 MiB body limit, ID-based access
  checks (other users' orders return 404).
* Containers run as non-root with a read-only root filesystem in ECS; images are scanned by
  Trivy in CI and on push to ECR.

## Possible extensions

Step Functions instead of choreography, a mock payment provider with webhooks, Redis cache
for the catalog (and a shared rate limiter), EKS + Helm, k6 load tests.
