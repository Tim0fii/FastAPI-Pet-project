from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def service_dir() -> Path:  # required by the shared plugin; unused here
    return Path(__file__).resolve().parent
