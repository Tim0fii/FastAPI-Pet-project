# ADR 0006: Rate limiting of `POST /auth/login`

* Status: accepted
* Date: 2026-11-26

## Decision

Defence in depth with two layers:

1. **Edge** — AWS WAF rate-based rule on `/auth/login` per client IP (100 requests per
   5 minutes) in AWS; `limit_req` in the local nginx gateway.
2. **Application** — an in-process sliding-window limiter in users-service keyed by
   **client IP and by email** (5 attempts / 60 s each by default), returning `429` with
   `Retry-After` as Problem Details. The email key stops distributed guessing against one
   account; responses for unknown emails take the same time (dummy hash verification).

## Consequences

* (+) No extra infrastructure (Redis) for a pet project; WAF covers volumetric abuse.
* (−) The in-app limit is per task: with N tasks the effective limit is up to N× higher.
  The next step would be a shared store (ElastiCache Redis) — listed as an extension.
