"""Reusable async Alembic ``env.py`` body."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from sqlalchemy import MetaData, pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine


def run_alembic_env(context: Any, metadata: MetaData, default_url: Callable[[], str]) -> None:
    """Run migrations offline or online. ``sqlalchemy.url`` in the Alembic config
    (set by tests) wins over the service settings."""
    config = context.config
    url: str = config.get_main_option("sqlalchemy.url") or default_url()

    if context.is_offline_mode():
        context.configure(url=url, target_metadata=metadata, literal_binds=True, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
        return

    def do_run(connection: Connection) -> None:
        context.configure(connection=connection, target_metadata=metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()

    async def run_async() -> None:
        engine = create_async_engine(url, poolclass=pool.NullPool)
        async with engine.connect() as connection:
            await connection.run_sync(do_run)
        await engine.dispose()

    connectable = config.attributes.get("connection")
    if connectable is not None:  # programmatic call with an existing sync connection
        do_run(connectable)
    else:
        asyncio.run(run_async())
