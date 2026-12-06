import pytest

from app.config import lending_database_url


@pytest.mark.parametrize("url", [
    "sqlite:///lending_db",
    "postgresql://lending@db/users_db",
    "postgresql://lending@db/lending_db?dbname=catalog_db",
    "invalid",
])
def test_invalid_or_foreign_database_url(monkeypatch, url):
    monkeypatch.setenv("LENDING_DATABASE_URL", url)
    with pytest.raises(RuntimeError, match="LENDING_DATABASE_URL"):
        lending_database_url()


def test_encoded_password_in_database_url(monkeypatch):
    monkeypatch.setenv("LENDING_DATABASE_URL", "postgresql://lending:test%40token@db/lending_db")
    url = lending_database_url()
    assert url.drivername == "postgresql+psycopg"
    assert url.password == "test@token"
    assert "test@token" not in str(url)
