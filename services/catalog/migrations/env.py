from alembic import context

from app.config import get_settings
from app.models import Base
from shop_common.migrations import run_alembic_env

run_alembic_env(context, Base.metadata, default_url=lambda: get_settings().database_url)
