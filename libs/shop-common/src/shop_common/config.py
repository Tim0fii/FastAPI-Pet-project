"""Base settings shared by every service.

All configuration comes from environment variables (12-factor). Secrets such as
``DB_PASSWORD`` and ``JWT_SECRET`` are injected at runtime: from ``.env``/compose
locally and from AWS Secrets Manager (via the ECS task definition) in AWS.
"""

from __future__ import annotations

from typing import Literal

from pydantic import SecretStr, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class BaseServiceSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    service_name: str = "service"
    environment: Literal["local", "test", "staging", "production"] = "local"
    log_level: str = "INFO"
    log_json: bool = True

    # --- database -------------------------------------------------------
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "postgres"
    db_user: str = "postgres"
    db_password: SecretStr = SecretStr("postgres")
    db_pool_size: int = 5
    db_max_overflow: int = 5
    # asyncpg sslmode; "require" in AWS (RDS enforces TLS), "disable"/"prefer" locally.
    db_ssl: Literal["disable", "prefer", "require", "verify-full"] = "prefer"

    # --- auth -------------------------------------------------------------
    jwt_secret: SecretStr = SecretStr("")  # validated at app start (>= 32 chars)
    jwt_algorithm: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_issuer: str = "shop-users"
    jwt_audience: str = "shop"
    jwt_ttl_seconds: int = 3600

    # --- http hardening ---------------------------------------------------
    max_body_bytes: int = 1_048_576  # 1 MiB

    # --- AWS / messaging ----------------------------------------------------
    aws_region: str = "us-east-1"
    aws_endpoint_url: str | None = None  # LocalStack locally, unset in AWS
    consumer_enabled: bool = True
    outbox_relay_enabled: bool = True
    sqs_wait_time_seconds: int = 10
    sqs_visibility_timeout: int = 30
    outbox_poll_interval: float = 0.5

    # --- observability ----------------------------------------------------
    otel_enabled: bool = False
    otel_exporter_otlp_endpoint: str = "http://localhost:4317"
    metrics_enabled: bool = True

    @computed_field  # type: ignore[prop-decorator]
    @property
    def database_url(self) -> str:
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
            query={"ssl": self.db_ssl},
        ).render_as_string(hide_password=False)
