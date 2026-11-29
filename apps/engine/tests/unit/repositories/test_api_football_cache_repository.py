import pytest

from bet_researcher.repositories.api_football_cache_repository import (
    ApiFootballCacheRepository,
)

pytestmark = pytest.mark.unit


def test_cache_key_is_stable_across_parameter_order() -> None:
    first = ApiFootballCacheRepository.cache_key("fixtures", {"season": 2026, "team": 42})
    second = ApiFootballCacheRepository.cache_key("fixtures", {"team": 42, "season": 2026})

    assert first == second
    assert len(first) == 64
