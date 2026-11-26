from functools import lru_cache

from pydantic_settings import SettingsConfigDict

from shop_common.config import BaseServiceSettings


class Settings(BaseServiceSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    service_name: str = "users"
    db_name: str = "users"
    # Emails that get the "admin" role on registration (bootstrap admin accounts).
    admin_emails: frozenset[str] = frozenset()
    login_rate_limit: int = 5
    login_rate_window_seconds: int = 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
