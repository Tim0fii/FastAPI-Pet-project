from functools import lru_cache

from pydantic_settings import SettingsConfigDict

from shop_common.config import BaseServiceSettings


class Settings(BaseServiceSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    service_name: str = "orders"
    db_name: str = "orders"
    catalog_url: str = "http://catalog:8000"
    catalog_timeout_seconds: float = 3.0
    order_events_topic_arn: str = ""
    stock_events_queue_url: str = ""
    max_order_lines: int = 50


@lru_cache
def get_settings() -> Settings:
    return Settings()
