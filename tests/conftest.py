"""Use disposable SQLite files for integration tests unless a database is supplied."""

import os

import pytest
from sqlalchemy.engine import URL


@pytest.fixture
def database_url(tmp_path):
    return os.getenv("SDLC_TEST_DATABASE_URL") or URL.create(
        "sqlite", database=str(tmp_path / "graphlab.sqlite3")
    ).render_as_string(hide_password=False)
