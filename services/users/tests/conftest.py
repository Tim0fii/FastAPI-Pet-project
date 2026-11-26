from pathlib import Path

import pytest
from fastapi import FastAPI

from app.config import Settings
from app.main import create_app
from shop_common.testing import TEST_JWT_SECRET, db_settings

pytest_plugins = ["shop_common.pytest_plugin"]

ADMIN_EMAIL = "admin@example.com"


@pytest.fixture(scope="session")
def service_dir() -> Path:
    return Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def settings(db_url: str) -> Settings:
    return Settings(
        environment="test",
        jwt_secret=TEST_JWT_SECRET,
        admin_emails=frozenset({ADMIN_EMAIL}),
        login_rate_limit=5,
        **db_settings(db_url),  # type: ignore[arg-type]
    )


@pytest.fixture(scope="session")
def app_factory() -> object:
    return create_app


@pytest.fixture(scope="session")
def truncate_tables() -> list[str]:
    return ["users"]


@pytest.fixture(autouse=True)
def _reset_rate_limiter(app: FastAPI) -> None:
    app.state.login_limiter.reset()
