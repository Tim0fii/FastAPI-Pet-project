# ADR 0005: A small shared library for cross-cutting concerns

* Status: accepted
* Date: 2026-11-26

## Context

All services need identical behaviour for error format (RFC 7807), JSON logging with
request ids, JWT verification, health/readiness, pagination, outbox, idempotent SQS
consumption and tracing. Copy-pasting this four times guarantees drift.

## Decision

`libs/shop-common` is a workspace package (uv workspace) that every service depends on.
It contains **only infrastructure code and event contracts** — no domain logic and no
models of any service. Each service image installs it non-editable.

## Consequences

* (+) One implementation of the hard parts (outbox, idempotency, backoff), tested once.
* (+) Event contracts (`shop_common.events`) are versioned in one place.
* (−) A change to the library rebuilds all services. Acceptable in a monorepo with CI;
  if services move to separate repos the library would be published to a private index
  (CodeArtifact) and versioned with semver.
