import pytest
from pydantic import ValidationError
from sales_core.settings import Settings


def test_database_url_comes_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@db.internal:5432/app")

    settings = Settings(_env_file=None)

    assert settings.database_url.hosts()[0]["host"] == "db.internal"


def test_non_postgres_database_url_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "mysql://u:p@db.internal/app")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)
