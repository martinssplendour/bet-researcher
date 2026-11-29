"""A fake GeminiGateway for the Gemini-powered services. No network, no SDK."""

import pytest

from bet_researcher.integrations.gemini_types import (
    GeminiError,
    GeminiReply,
    GeminiRequest,
    ThoughtCallback,
)


class FakeGemini:
    """Replays canned replies (or errors) in order and records every request."""

    def __init__(self, *replies: GeminiReply | GeminiError, thoughts: tuple[str, ...] = ()) -> None:
        self._replies = list(replies)
        self._thoughts = thoughts
        self.requests: list[GeminiRequest] = []

    async def generate(
        self, request: GeminiRequest, on_thought: ThoughtCallback | None = None
    ) -> GeminiReply:
        self.requests.append(request)
        if on_thought is not None:
            for thought in self._thoughts:
                await on_thought(thought)
        reply = self._replies.pop(0)
        if isinstance(reply, GeminiError):
            raise reply
        return reply


@pytest.fixture
def fake_gemini() -> type[FakeGemini]:
    """The FakeGemini class; build one per test with the replies it should give."""
    return FakeGemini
