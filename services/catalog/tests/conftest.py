from pathlib import Path

import pytest

from app.config import Settings
from app.main import create_app
from shop_common.pytest_plugin import AwsResources, aws_settings
from shop_common.testing import TEST_JWT_SECRET, db_settings

pytest_plugins = ["shop_common.pytest_plugin"]


@pytest.fixture(scope="session")
def service_dir() -> Path:
    return Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def settings(db_url: str, aws: AwsResources) -> Settings:
    return Settings(
        environment="test",
        jwt_secret=TEST_JWT_SECRET,
        stock_events_topic_arn=aws.topics["stock-events"],
        order_events_queue_url=aws.queues["catalog-order-events"],
        **db_settings(db_url),  # type: ignore[arg-type]
        **aws_settings(aws),
    )


@pytest.fixture(scope="session")
def app_factory() -> object:
    return create_app


@pytest.fixture(scope="session")
def truncate_tables() -> list[str]:
    return ["reservations", "products", "outbox", "processed_events"]
