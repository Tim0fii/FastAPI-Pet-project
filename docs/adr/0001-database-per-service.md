# ADR 0001: A separate database per service

* Status: accepted
* Date: 2026-11-26

## Context

Four services (users, catalog, orders, notifications) evolve and deploy independently.
A shared schema would couple their release cycles: one service's migration could break
another, and nothing would stop a service from reading or writing someone else's tables.

## Decision

Every service owns its data exclusively:

* its own PostgreSQL database and its own Alembic migration history;
* its own DB login role, which can connect **only** to that database;
* other services get its data only through its HTTP API or through events.

Locally each service gets its own Postgres container. In AWS, to keep the pet-project
bill small, one RDS instance hosts four databases. The `db-bootstrap` ECS task
(`shop_common.db_bootstrap`) creates `<service>_svc` roles that own their database, with
`CONNECT` revoked from `PUBLIC`, so isolation is enforced by the database, not by convention.

## Consequences

* (+) Independent schema changes and deploys; clear ownership; blast radius of a bad
  migration is one service.
* (+) Moving a hot service to its own RDS instance later is a configuration change
  (`DB_HOST`), not a refactor.
* (−) No cross-service joins or transactions. Orders snapshot product name and price at
  order time; cross-service consistency is eventual and handled by the saga (ADR 0003).
* (−) A shared RDS instance is still a shared failure and noisy-neighbour domain. Accepted
  for cost; production could use separate instances (`db_instance_class`, `multi_az`).
