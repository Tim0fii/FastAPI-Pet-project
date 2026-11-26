from functools import lru_cache

from pydantic_settings import SettingsConfigDict

from shop_common.config import BaseServiceSettings


class Settings(BaseServiceSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    service_name: str = "notifications"
    db_name: str = "notifications"
    order_events_queue_url: str = ""
    outbox_relay_enabled: bool = False  # notifications publishes no events


@lru_cache
def get_settings() -> Settings:
    return Settings()
