"""Daily quota state for the API-Football free-plan budget."""

from collections.abc import Mapping
from dataclasses import dataclass

from bet_researcher.core.errors import IntegrationError

DAILY_LIMIT_HEADER = "x-ratelimit-requests-limit"
DAILY_REMAINING_HEADER = "x-ratelimit-requests-remaining"
MINUTE_LIMIT_HEADER = "x-ratelimit-limit"
MINUTE_REMAINING_HEADER = "x-ratelimit-remaining"


@dataclass(frozen=True, slots=True)
class ApiFootballQuota:
    daily_limit: int
    daily_remaining: int
    minute_limit: int | None = None
    minute_remaining: int | None = None


class ApiFootballBudget:
    """Refuse non-cached calls before they consume the protected daily reserve."""

    def __init__(self, *, daily_reserve: int = 15) -> None:
        if daily_reserve < 0:
            raise ValueError("daily_reserve cannot be negative.")
        self._daily_reserve = daily_reserve
        self._quota: ApiFootballQuota | None = None

    @property
    def quota(self) -> ApiFootballQuota | None:
        return self._quota

    def record_status(self, *, daily_limit: int, current: int) -> ApiFootballQuota:
        self._quota = ApiFootballQuota(
            daily_limit=daily_limit,
            daily_remaining=max(daily_limit - current, 0),
        )
        return self._quota

    def record_headers(self, headers: Mapping[str, str]) -> ApiFootballQuota | None:
        daily_limit = _integer_header(headers, DAILY_LIMIT_HEADER)
        daily_remaining = _integer_header(headers, DAILY_REMAINING_HEADER)
        minute_limit = _integer_header(headers, MINUTE_LIMIT_HEADER)
        minute_remaining = _integer_header(headers, MINUTE_REMAINING_HEADER)

        if daily_limit is None or daily_remaining is None:
            if self._quota is None:
                return None
            daily_limit = self._quota.daily_limit
            daily_remaining = max(self._quota.daily_remaining - 1, 0)

        self._quota = ApiFootballQuota(
            daily_limit=daily_limit,
            daily_remaining=daily_remaining,
            minute_limit=minute_limit,
            minute_remaining=minute_remaining,
        )
        return self._quota

    def ensure_available(self) -> None:
        if self._quota is None:
            raise IntegrationError("API-Football quota must be checked before requesting data.")
        if self._quota.daily_remaining <= self._daily_reserve:
            raise IntegrationError(
                "API-Football daily reserve reached; use cached data or wait for the UTC reset."
            )


def _integer_header(headers: Mapping[str, str], name: str) -> int | None:
    value = headers.get(name)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None
