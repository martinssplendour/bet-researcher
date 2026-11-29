import pytest

from bet_researcher.core.errors import IntegrationError
from bet_researcher.integrations.api_football_budget import ApiFootballBudget

pytestmark = pytest.mark.unit


def test_status_and_headers_update_authoritative_quota() -> None:
    budget = ApiFootballBudget(daily_reserve=15)

    initial = budget.record_status(daily_limit=100, current=12)
    updated = budget.record_headers(
        {
            "x-ratelimit-requests-limit": "100",
            "x-ratelimit-requests-remaining": "87",
            "x-ratelimit-limit": "10",
            "x-ratelimit-remaining": "9",
        }
    )

    assert initial.daily_remaining == 88
    assert updated is not None
    assert updated.daily_remaining == 87
    assert updated.minute_remaining == 9


def test_protected_reserve_cannot_be_spent() -> None:
    budget = ApiFootballBudget(daily_reserve=15)
    budget.record_status(daily_limit=100, current=85)

    with pytest.raises(IntegrationError, match="daily reserve reached"):
        budget.ensure_available()
