"""Integration tests against real Postgres + LocalStack (testcontainers)."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator

import asyncpg
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from testcontainers.community.postgres import PostgresContainer

from shop_common.db_bootstrap import ServiceDb, bootstrap
from shop_common.events import EventEnvelope
from shop_common.outbox import OutboxMixin, OutboxRelay, ProcessedEventMixin, add_outbox_event
from shop_common.testing import create_database, postgres_container


class Base(DeclarativeBase):
    pass


class Outbox(OutboxMixin, Base):
    __tablename__ = "outbox"


class Processed(ProcessedEventMixin, Base):
    __tablename__ = "processed_events"


@pytest.fixture(scope="module")
def pg_url() -> Iterator[tuple[PostgresContainer, str]]:
    with postgres_container() as pg:
        yield pg, create_database(pg, "lib")


@pytest.fixture(scope="module")
async def sessions(
    pg_url: tuple[PostgresContainer, str],
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(pg_url[1])
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


class FlakyPublisher:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, dict[str, str]]] = []
        self.fail_next = 0

    async def publish(self, topic_arn: str, message: str, attributes: dict[str, str]) -> None:
        if self.fail_next:
            self.fail_next -= 1
            raise RuntimeError("SNS throttled")
        self.sent.append((topic_arn, message, attributes))


async def stage(sessions: async_sessionmaker[AsyncSession], topic: str = "t") -> uuid.UUID:
    from pydantic import BaseModel

    class P(BaseModel):
        n: int = 1

    async with sessions() as s, s.begin():
        env = add_outbox_event(s, Outbox, topic=topic, payload=P(), event_type="E", producer="x")
    return env.event_id


async def test_outbox_relay_retries_and_preserves_order(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    first, second = await stage(sessions), await stage(sessions)
    publisher = FlakyPublisher()
    publisher.fail_next = 1
    relay = OutboxRelay(sessions, Outbox, publisher, {"t": "arn:t"})

    assert await relay.publish_pending() == 0  # first publish failed -> nothing sent
    async with sessions() as s:
        row = await s.get(Outbox, first)
        assert row is not None
        assert row.attempts == 1
        assert row.last_error == "SNS throttled"

    assert await relay.publish_pending() == 2
    ids = [EventEnvelope.model_validate_json(m).event_id for _, m, _ in publisher.sent]
    assert ids == [first, second]
    assert publisher.sent[0][2]["event_type"] == "E"
    assert await relay.publish_pending() == 0  # nothing left


async def test_outbox_unknown_topic_is_recorded(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    event_id = await stage(sessions, topic="nope")
    relay = OutboxRelay(sessions, Outbox, FlakyPublisher(), {})
    assert await relay.publish_pending() == 0
    async with sessions() as s:
        row = await s.get(Outbox, event_id)
        assert row is not None
        assert "no topic ARN" in (row.last_error or "")
        await s.delete(row)
        await s.commit()


async def test_relay_run_loop_can_be_cancelled(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await stage(sessions)
    publisher = FlakyPublisher()
    relay = OutboxRelay(sessions, Outbox, publisher, {"t": "arn:t"}, poll_interval=0.05)
    task = asyncio.create_task(relay.run())
    for _ in range(50):
        if publisher.sent:
            break
        await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert publisher.sent
    async with sessions() as s:
        assert (await s.scalars(select(Outbox).where(Outbox.published_at.is_(None)))).all() == []


async def test_db_bootstrap_is_idempotent_and_isolates(
    pg_url: tuple[PostgresContainer, str],
) -> None:
    pg, _ = pg_url
    host, port = pg.get_container_host_ip(), int(pg.get_exposed_port(5432))
    conn = await asyncpg.connect(
        host=host, port=port, user=pg.username, password=pg.password, database=pg.dbname
    )
    plan = [ServiceDb("alpha", "alpha_svc", "pw-a'1"), ServiceDb("beta", "beta_svc", "pw-b")]
    try:
        await bootstrap(conn, pg.username, plan)
        await bootstrap(conn, pg.username, plan)  # second run must not fail
    finally:
        await conn.close()

    ok = await asyncpg.connect(
        host=host, port=port, user="alpha_svc", password="pw-a'1", database="alpha"
    )
    await ok.execute("CREATE TABLE t (id int)")  # owner can create tables
    await ok.close()
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await asyncpg.connect(
            host=host, port=port, user="alpha_svc", password="pw-a'1", database="beta"
        )
