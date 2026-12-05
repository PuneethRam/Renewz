import pytest

from renewz_core.settings import Settings


@pytest.mark.parametrize(
    "given",
    [
        "postgres://u:p@db:5432/renewz",
        "postgresql://u:p@db:5432/renewz",
        "postgresql+psycopg://u:p@db:5432/renewz",
    ],
)
def test_host_database_urls_use_psycopg3(given):
    assert Settings(database_url=given).database_url == "postgresql+psycopg://u:p@db:5432/renewz"
