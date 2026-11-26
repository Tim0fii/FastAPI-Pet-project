from pathlib import Path

from testcontainers.community.postgres import PostgresContainer

from shop_common.testing import assert_migrations_roundtrip


def test_migrations_upgrade_downgrade_roundtrip(pg: PostgresContainer, service_dir: Path) -> None:
    assert_migrations_roundtrip(
        service_dir, pg, {"products", "reservations", "outbox", "processed_events"}
    )
