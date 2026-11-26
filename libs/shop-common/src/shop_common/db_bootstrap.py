"""One-off task that prepares the shared RDS instance: one database + one login role per
service, each role allowed to connect only to its own database.

Run in AWS as an ECS task before migrations (see scripts/deploy.sh)::

    python -m shop_common.db_bootstrap

Environment:
    DB_HOST, DB_PORT, DB_MASTER_USER, DB_MASTER_PASSWORD
    BOOTSTRAP_SERVICES=users,catalog,orders,notifications
    <SERVICE>_DB_PASSWORD   e.g. USERS_DB_PASSWORD (from Secrets Manager)

The task is idempotent: it can run on every deploy.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from dataclasses import dataclass

import asyncpg

_IDENT = re.compile(r"^[a-z][a-z0-9_]{0,62}$")


@dataclass(frozen=True)
class ServiceDb:
    database: str
    role: str
    password: str


def _ident(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"unsafe identifier: {name!r}")
    return f'"{name}"'


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def plan_from_env(env: dict[str, str]) -> list[ServiceDb]:
    services = [s.strip() for s in env.get("BOOTSTRAP_SERVICES", "").split(",") if s.strip()]
    plan = []
    for svc in services:
        password = env.get(f"{svc.upper()}_DB_PASSWORD")
        if not password:
            raise ValueError(f"{svc.upper()}_DB_PASSWORD is not set")
        plan.append(ServiceDb(database=svc, role=f"{svc}_svc", password=password))
    return plan


async def bootstrap(conn: asyncpg.Connection, master_user: str, plan: list[ServiceDb]) -> None:
    for item in plan:
        role, db = _ident(item.role), _ident(item.database)
        exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", item.role)
        verb = "ALTER" if exists else "CREATE"
        await conn.execute(f"{verb} ROLE {role} WITH LOGIN PASSWORD {_literal(item.password)}")
        # Needed so the (non-superuser) RDS master can hand ownership to the role.
        await conn.execute(f"GRANT {role} TO {_ident(master_user)}")
        if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", item.database):
            await conn.execute(f"CREATE DATABASE {db} OWNER {role}")
        await conn.execute(f"REVOKE ALL ON DATABASE {db} FROM PUBLIC")
        await conn.execute(f"GRANT CONNECT, TEMPORARY ON DATABASE {db} TO {role}")
        print(f"bootstrapped database={item.database} role={item.role}")


async def main() -> None:
    env = dict(os.environ)
    plan = plan_from_env(env)
    master_user = env["DB_MASTER_USER"]
    conn = await asyncpg.connect(
        host=env["DB_HOST"],
        port=int(env.get("DB_PORT", "5432")),
        user=master_user,
        password=env["DB_MASTER_PASSWORD"],
        database=env.get("DB_MASTER_DATABASE", "postgres"),
        ssl="prefer",
    )
    try:
        await bootstrap(conn, master_user, plan)
    finally:
        await conn.close()


if __name__ == "__main__":  # pragma: no cover
    try:
        asyncio.run(main())
    except Exception as exc:
        print(f"bootstrap failed: {exc}", file=sys.stderr)
        sys.exit(1)
