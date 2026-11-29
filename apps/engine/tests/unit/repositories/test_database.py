from typing import Any

import pytest

from bet_researcher.repositories import database

pytestmark = pytest.mark.unit


def test_database_engine_uses_a_bounded_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}
    sentinel = object()

    def fake_create_async_engine(url: str, **options: object) -> object:
        captured["url"] = url
        captured.update(options)
        return sentinel

    monkeypatch.setattr(database, "create_async_engine", fake_create_async_engine)

    result = database.create_database_engine("postgresql+asyncpg://example/db", echo=True)

    assert result is sentinel
    assert captured == {
        "url": "postgresql+asyncpg://example/db",
        "echo": True,
        "pool_pre_ping": True,
        "pool_size": 3,
        "max_overflow": 0,
        "pool_timeout": 30,
        "pool_recycle": 300,
    }


def test_database_engine_rejects_a_blank_url() -> None:
    with pytest.raises(ValueError, match="cannot be blank"):
        database.create_database_engine("  ")
