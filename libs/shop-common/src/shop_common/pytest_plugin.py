"""Pytest fixtures shared by all service test suites.

A service's ``tests/conftest.py`` enables it with
``pytest_plugins = ["shop_common.pytest_plugin"]`` and provides four fixtures:

* ``service_dir`` - path of the service (for Alembic)
* ``settings``    - the service ``Settings`` (built from ``db_url`` / ``aws``)
* ``app_factory`` - the service ``create_app``
* ``truncate_tables`` - tables wiped after every test
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import boto3
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from testcontainers.community.localstack import LocalStackContainer
from testcontainers.community.postgres import PostgresContainer

from shop_common.auth import Role, create_access_token
from shop_common.config import BaseServiceSettings
from shop_common.testing import (
    create_database,
    localstack_container,
    migrate,
    postgres_container,
)


@dataclass(frozen=True)
class AwsResources:
    """Topics/queues mirroring docker/localstack/init-aws.sh, created per test session."""

    endpoint_url: str
    region: str
    topics: dict[str, str]  # name -> arn
    queues: dict[str, str]  # name -> url

    def client(self, service: str) -> Any:
        return boto3.client(  # type: ignore[call-overload]
            service,
            endpoint_url=self.endpoint_url,
            region_name=self.region,
            aws_access_key_id="test",
            aws_secret_access_key="test",  # noqa: S106 - LocalStack dummy credentials
        )

    async def wait_for_event(
        self,
        queue: str,
        predicate: Callable[[dict[str, Any]], bool],
        timeout: float = 20.0,
    ) -> dict[str, Any]:
        """Async wrapper: boto3 is blocking and must not stall the app's event loop."""
        return await asyncio.to_thread(self.wait_for_event_sync, queue, predicate, timeout)

    def wait_for_event_sync(
        self,
        queue: str,
        predicate: Callable[[dict[str, Any]], bool],
        timeout: float = 20.0,
    ) -> dict[str, Any]:
        """Poll ``queue`` until an envelope matching ``predicate`` arrives; return it.

        Non-matching messages are deleted (the tap queues see every event).
        """
        sqs = self.client("sqs")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            resp = sqs.receive_message(
                QueueUrl=self.queues[queue], MaxNumberOfMessages=10, WaitTimeSeconds=1
            )
            for msg in resp.get("Messages", []):
                sqs.delete_message(QueueUrl=self.queues[queue], ReceiptHandle=msg["ReceiptHandle"])
                body: dict[str, Any] = json.loads(msg["Body"])
                if predicate(body):
                    return body
        raise AssertionError(f"no matching event on {queue} within {timeout}s")

    def publish(self, topic: str, envelope: dict[str, Any]) -> None:
        self.client("sns").publish(
            TopicArn=self.topics[topic],
            Message=json.dumps(envelope),
            MessageAttributes={
                "event_type": {"DataType": "String", "StringValue": envelope["event_type"]}
            },
        )

    def send(self, queue: str, envelope: dict[str, Any]) -> None:
        """Deliver straight to a queue (simulates an SQS redelivery / duplicate)."""
        self.client("sqs").send_message(
            QueueUrl=self.queues[queue], MessageBody=json.dumps(envelope)
        )


def create_aws_resources(
    endpoint_url: str,
    region: str,
    topics: list[str],
    queues: dict[str, tuple[str, list[str]] | None],
    *,
    max_receive_count: int = 3,
    visibility_timeout: int = 5,
) -> AwsResources:
    """Create SNS topics and SQS queues (each with a DLQ).

    ``queues`` maps queue name -> (topic to subscribe to, event_type filter) or None.
    """
    res = AwsResources(endpoint_url, region, {}, {})
    sns, sqs = res.client("sns"), res.client("sqs")
    for name in topics:
        res.topics[name] = sns.create_topic(Name=name)["TopicArn"]
    for name, subscription in queues.items():
        dlq_url = sqs.create_queue(QueueName=f"{name}-dlq")["QueueUrl"]
        dlq_arn = sqs.get_queue_attributes(QueueUrl=dlq_url, AttributeNames=["QueueArn"])[
            "Attributes"
        ]["QueueArn"]
        url = sqs.create_queue(
            QueueName=name,
            Attributes={
                "VisibilityTimeout": str(visibility_timeout),
                "RedrivePolicy": (
                    f'{{"deadLetterTargetArn":"{dlq_arn}","maxReceiveCount":"{max_receive_count}"}}'
                ),
            },
        )["QueueUrl"]
        res.queues[name] = url
        res.queues[f"{name}-dlq"] = dlq_url
        if subscription is not None:
            topic, event_types = subscription
            arn = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"][
                "QueueArn"
            ]
            attrs = {"RawMessageDelivery": "true"}
            if event_types:
                attrs["FilterPolicy"] = json.dumps({"event_type": event_types})
            sns.subscribe(
                TopicArn=res.topics[topic], Protocol="sqs", Endpoint=arn, Attributes=attrs
            )
    return res


STANDARD_TOPICS = ["order-events", "stock-events"]
STANDARD_QUEUES: dict[str, tuple[str, list[str]] | None] = {
    "catalog-order-events": ("order-events", ["OrderCreated"]),
    "orders-stock-events": ("stock-events", ["StockReserved", "StockRejected"]),
    "notifications-order-events": ("order-events", ["OrderStatusChanged"]),
    # Test-only taps that see every event on a topic.
    "tap-order-events": ("order-events", []),
    "tap-stock-events": ("stock-events", []),
}


@pytest.fixture(scope="session")
def pg() -> Iterator[PostgresContainer]:
    with postgres_container() as container:
        yield container


@pytest.fixture(scope="session")
def localstack() -> Iterator[LocalStackContainer]:
    with localstack_container() as container:
        yield container


@pytest.fixture(scope="session")
def aws(localstack: LocalStackContainer) -> AwsResources:
    # aioboto3 in the services uses the default credential chain. LocalStack derives
    # the account id from the access key, so everyone must use the same dummy key.
    os.environ["AWS_ACCESS_KEY_ID"] = "test"
    os.environ["AWS_SECRET_ACCESS_KEY"] = "test"
    os.environ.pop("AWS_SESSION_TOKEN", None)
    os.environ.pop("AWS_PROFILE", None)
    return create_aws_resources(
        localstack.get_url(), localstack.region_name, STANDARD_TOPICS, STANDARD_QUEUES
    )


@pytest.fixture(scope="session")
def db_url(pg: PostgresContainer, service_dir: Path) -> str:
    url = create_database(pg, service_dir.name)
    migrate(service_dir, url)
    return url


@pytest.fixture(scope="session")
async def app(
    settings: BaseServiceSettings, app_factory: Callable[[Any], FastAPI]
) -> AsyncIterator[FastAPI]:
    application = app_factory(settings)
    async with LifespanManager(application, startup_timeout=30):
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture(autouse=True)
async def _truncate(app: FastAPI, truncate_tables: list[str]) -> AsyncIterator[None]:
    yield
    # DELETE (row locks) rather than TRUNCATE (ACCESS EXCLUSIVE): background workers
    # may still be polling these tables.
    async with app.state.db.engine.begin() as conn:
        for table in truncate_tables:
            await conn.execute(text(f"DELETE FROM {table}"))


@pytest.fixture
def make_token(settings: BaseServiceSettings) -> Callable[..., tuple[uuid.UUID, dict[str, str]]]:
    """Return (user_id, auth headers) for a freshly minted token."""

    def _make(
        role: Role = "user", user_id: uuid.UUID | None = None
    ) -> tuple[uuid.UUID, dict[str, str]]:
        uid = user_id or uuid.uuid4()
        token = create_access_token(settings, user_id=uid, email=f"{uid.hex[:8]}@t.io", role=role)
        return uid, {"Authorization": f"Bearer {token}"}

    return _make


def aws_settings(aws: AwsResources) -> dict[str, Any]:
    return {
        "aws_endpoint_url": aws.endpoint_url,
        "aws_region": aws.region,
        "sqs_wait_time_seconds": 1,
        "outbox_poll_interval": 0.1,
    }
