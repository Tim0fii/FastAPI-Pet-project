from functools import lru_cache

from pydantic_settings import SettingsConfigDict

from shop_common.config import BaseServiceSettings


class Settings(BaseServiceSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    service_name: str = "catalog"
    db_name: str = "catalog"
    stock_events_topic_arn: str = ""
    order_events_queue_url: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
