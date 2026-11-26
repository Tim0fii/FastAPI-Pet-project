"""Test helpers shared by the services' integration test suites.

Real infrastructure only: PostgreSQL and LocalStack run in Docker via testcontainers.
Image names can be overridden (e.g. to use a registry mirror) with
``TEST_POSTGRES_IMAGE`` / ``TEST_LOCALSTACK_IMAGE``.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import asyncpg
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.localstack import LocalStackContainer
from testcontainers.community.postgres import PostgresContainer

POSTGRES_IMAGE = os.getenv("TEST_POSTGRES_IMAGE", "postgres:16-alpine")
LOCALSTACK_IMAGE = os.getenv("TEST_LOCALSTACK_IMAGE", "localstack/localstack:4.12")


@contextmanager
def postgres_container() -> Iterator[PostgresContainer]:
    with PostgresContainer(POSTGRES_IMAGE, driver="asyncpg") as pg:
        yield pg


@contextmanager
def localstack_container() -> Iterator[LocalStackContainer]:
    container = LocalStackContainer(image=LOCALSTACK_IMAGE).with_services("sqs", "sns")
    with container as ls:
        yield ls


def async_url(pg: PostgresContainer, database: str | None = None) -> str:
    url = make_url(pg.get_connection_url())
    if database is not None:
        url = url.set(database=database)
    return url.render_as_string(hide_password=False)


def create_database(pg: PostgresContainer, prefix: str = "test") -> str:
    """Create a fresh empty database inside the container and return its async URL.

    Must be called from synchronous code (fixtures / sync tests).
    """
    name = f"{prefix}_{uuid.uuid4().hex[:8]}"

    async def _create() -> None:
        conn = await asyncpg.connect(
            host=pg.get_container_host_ip(),
            port=int(pg.get_exposed_port(5432)),
            user=pg.username,
            password=pg.password,
            database=pg.dbname,
        )
        try:
            await conn.execute(f'CREATE DATABASE "{name}"')
        finally:
            await conn.close()

    asyncio.run(_create())
    return async_url(pg, name)


def alembic_config(service_dir: Path, url: str) -> Config:
    cfg = Config(str(service_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(service_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return cfg


def migrate(service_dir: Path, url: str, revision: str = "head") -> None:
    command.upgrade(alembic_config(service_dir, url), revision)


def downgrade(service_dir: Path, url: str, revision: str = "base") -> None:
    command.downgrade(alembic_config(service_dir, url), revision)


def db_settings(url: str) -> dict[str, object]:
    """Translate a DB URL into ``BaseServiceSettings`` keyword arguments."""
    u = make_url(url)
    return {
        "db_host": u.host,
        "db_port": u.port,
        "db_name": u.database,
        "db_user": u.username,
        "db_password": u.password,
    }


TEST_JWT_SECRET = "test-only-jwt-secret-0123456789abcdef"


def table_names(url: str) -> set[str]:
    """Return the table names in the database (sync helper for migration tests)."""

    async def _inner() -> set[str]:
        engine = create_async_engine(url)
        try:
            async with engine.connect() as conn:
                return await conn.run_sync(lambda c: set(inspect(c).get_table_names()))
        finally:
            await engine.dispose()

    return asyncio.run(_inner())


def assert_migrations_roundtrip(service_dir: Path, pg: PostgresContainer, tables: set[str]) -> None:
    """upgrade head on an empty DB -> downgrade base -> upgrade head again."""
    url = create_database(pg, "migrations")
    migrate(service_dir, url)
    assert tables | {"alembic_version"} <= table_names(url)
    downgrade(service_dir, url, "base")
    assert table_names(url) == {"alembic_version"}
    migrate(service_dir, url)
    assert tables <= table_names(url)
    script = ScriptDirectory.from_config(alembic_config(service_dir, url))
    assert len(script.get_heads()) == 1, "migrations must have a single head"
