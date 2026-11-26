import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from app.catalog_client import CatalogClient
from app.config import Settings
from app.main import create_app
from shop_common.http import make_http_client
from shop_common.pytest_plugin import AwsResources, aws_settings
from shop_common.testing import TEST_JWT_SECRET, db_settings

pytest_plugins = ["shop_common.pytest_plugin"]


@dataclass
class FakeCatalog:
    """Stands in for catalog-service over HTTP (httpx.MockTransport)."""

    products: dict[str, dict[str, str]] = field(default_factory=dict)
    fail_with: int | None = None
    unreachable: bool = False
    requests: list[httpx.Request] = field(default_factory=list)

    def add(self, name: str = "Widget", price: str = "10.00") -> uuid.UUID:
        pid = uuid.uuid4()
        self.products[str(pid)] = {"id": str(pid), "name": name, "price": price}
        return pid

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.unreachable:
            raise httpx.ConnectError("connection refused", request=request)
        if self.fail_with:
            return httpx.Response(self.fail_with, json={"title": "boom"})
        pid = request.url.path.rsplit("/", 1)[-1]
        if pid not in self.products:
            return httpx.Response(404, json={"title": "Not Found"})
        return httpx.Response(200, content=json.dumps(self.products[pid]))

    def reset(self) -> None:
        self.products.clear()
        self.requests.clear()
        self.fail_with = None
        self.unreachable = False


@pytest.fixture(scope="session")
def fake_catalog() -> FakeCatalog:
    return FakeCatalog()


@pytest.fixture(autouse=True)
def _reset_catalog(fake_catalog: FakeCatalog) -> None:
    fake_catalog.reset()


@pytest.fixture(scope="session")
def service_dir() -> Path:
    return Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def settings(db_url: str, aws: AwsResources) -> Settings:
    return Settings(
        environment="test",
        jwt_secret=TEST_JWT_SECRET,
        order_events_topic_arn=aws.topics["order-events"],
        stock_events_queue_url=aws.queues["orders-stock-events"],
        **db_settings(db_url),  # type: ignore[arg-type]
        **aws_settings(aws),
    )


@pytest.fixture(scope="session")
def app_factory(fake_catalog: FakeCatalog) -> Callable[[Settings], FastAPI]:
    def factory(settings: Settings) -> FastAPI:
        app = create_app(settings)
        app.state.catalog = CatalogClient(
            make_http_client("http://catalog", transport=httpx.MockTransport(fake_catalog.handler))
        )
        return app

    return factory


@pytest.fixture(scope="session")
def truncate_tables() -> list[str]:
    return ["order_items", "orders", "outbox", "processed_events"]


def money(value: str) -> Decimal:
    return Decimal(value)
