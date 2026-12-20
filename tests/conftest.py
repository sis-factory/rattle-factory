import os

import pytest


@pytest.fixture
def database_url():
    """A real Postgres when FACTORY_TEST_DATABASE_URL is set; skipped otherwise."""
    url = os.environ.get("FACTORY_TEST_DATABASE_URL")
    if not url:
        pytest.skip("FACTORY_TEST_DATABASE_URL is not set")
    return url
