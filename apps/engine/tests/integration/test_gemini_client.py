"""GeminiClient against Gemini's documented REST shapes, served by a fake HTTP transport.

The responses are hand-written from the API reference, not recorded from live calls, and no
request ever leaves the machine.
"""

import asyncio
import base64
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx2
import pytest
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from bet_researcher.core.errors import ConfigurationError, DomainError
from bet_researcher.core.settings import Settings
from bet_researcher.integrations.gemini_client import GeminiClient, build_gemini_client
from bet_researcher.integrations.gemini_types import (
    GeminiError,
    GeminiImage,
    GeminiRequest,
    SearchWindow,
)

pytestmark = pytest.mark.integration

MODEL = "gemini-test-model"
API_KEY = "gemini-test-key"
Handler = Callable[[httpx2.Request], Any]


def make_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://user:pass@localhost:5432/test",
        api_football_key="api-football-test-key",
        gemini_api_key=API_KEY,
        gemini_model=MODEL,
    )


class Server:
    """Records requests and answers each with the next canned response."""

    def __init__(self, *responses: httpx2.Response | Handler) -> None:
        self._responses = list(responses)
        self.requests: list[httpx2.Request] = []

    async def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        response = self._responses.pop(0)
        if isinstance(response, httpx2.Response):
            return response
        result = response(request)
        reply = await result if asyncio.iscoroutine(result) else result
        assert isinstance(reply, httpx2.Response)
        return reply

    @property
    def body(self) -> dict[str, Any]:
        return json.loads(self.requests[-1].content)  # type: ignore[no-any-return]


def answer(
    *parts: dict[str, Any],
    finish: str = "STOP",
    grounding: dict[str, Any] | None = None,
) -> httpx2.Response:
    candidate: dict[str, Any] = {
        "content": {"role": "model", "parts": list(parts)},
        "finishReason": finish,
    }
    if grounding is not None:
        candidate["groundingMetadata"] = grounding
    return httpx2.Response(200, json={"candidates": [candidate], "modelVersion": "gemini-test-001"})


def client_for(server: Server, retry_attempts: int = 1) -> GeminiClient:
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(server))
    return build_gemini_client(make_settings(), http_client=http, retry_attempts=retry_attempts)


def request(**overrides: Any) -> GeminiRequest:
    return GeminiRequest(**{"system_instruction": "Be careful.", "prompt": "Hello", **overrides})


def test_request_carries_model_key_system_instruction_and_low_cost_thinking() -> None:
    server = Server(answer({"text": "Hi"}))

    asyncio.run(client_for(server).generate(request()))

    sent = server.requests[-1]
    assert sent.url.path.endswith(f"models/{MODEL}:generateContent")
    assert sent.headers["x-goog-api-key"] == API_KEY
    assert server.body["systemInstruction"]["parts"][0]["text"] == "Be careful."
    assert server.body["contents"][0]["parts"][0]["text"] == "Hello"
    thinking = server.body["generationConfig"]["thinkingConfig"]
    assert thinking["thinking_level"] == "LOW"
    assert thinking["include_thoughts"] is False
    assert "tools" not in server.body


def test_search_requests_turn_on_google_search_within_the_window() -> None:
    server = Server(answer({"text": "Hi"}))
    window = SearchWindow(
        start=datetime(2026, 11, 20, 12, tzinfo=UTC), end=datetime(2026, 11, 27, 12, tzinfo=UTC)
    )

    asyncio.run(client_for(server).generate(request(search=window)))

    time_range = server.body["tools"][0]["googleSearch"]["timeRangeFilter"]
    assert datetime.fromisoformat(time_range["start_time"]) == window.start
    assert datetime.fromisoformat(time_range["end_time"]) == window.end


class Inner(BaseModel):
    goals: int


class Outer(BaseModel):
    home: Inner
    away: Inner


def test_schema_requests_ask_for_json_with_nested_definitions_inlined() -> None:
    server = Server(answer({"text": "{}"}))

    asyncio.run(client_for(server).generate(request(response_schema=Outer.model_json_schema())))

    config = server.body["generationConfig"]
    schema = config["responseJsonSchema"]
    assert config["responseMimeType"] == "application/json"
    assert "$ref" not in json.dumps(schema)
    assert "$defs" not in schema
    assert schema["properties"]["home"]["properties"]["goals"]["type"] == "integer"


def test_images_are_sent_inline() -> None:
    server = Server(answer({"text": "Hi"}))
    image = GeminiImage(data=b"\x89PNG\r\n\x1a\nfake", mime_type="image/png")

    asyncio.run(client_for(server).generate(request(images=(image,))))

    inline = server.body["contents"][0]["parts"][1]["inlineData"]
    assert inline["mime_type"] == "image/png"
    assert base64.b64decode(inline["data"]) == image.data


def test_thought_summaries_are_kept_apart_from_the_answer() -> None:
    server = Server(answer({"text": "Weighing Kane.", "thought": True}, {"text": "Answer."}))

    reply = asyncio.run(client_for(server).generate(request(include_thoughts=True)))

    assert reply.text == "Answer."
    assert reply.thoughts == ("Weighing Kane.",)
    assert reply.model_version == "gemini-test-001"


def test_grounding_sources_spans_and_search_suggestions_are_resolved() -> None:
    text = "Müller is fit. Kane is out."
    kane_start_bytes = len("Müller is fit. ".encode())
    grounding = {
        "webSearchQueries": ["Bayern team news"],
        "searchEntryPoint": {"renderedContent": "<div class='chips'>Bayern team news</div>"},
        "groundingChunks": [
            {"web": {"uri": "https://grounding.example/kicker", "title": "kicker.de"}},
            {"web": {"title": "no link"}},
            {"web": {"uri": "https://grounding.example/bild", "domain": "bild.de"}},
        ],
        "groundingSupports": [
            {
                "segment": {"startIndex": kane_start_bytes, "endIndex": 99, "text": "Kane is out."},
                "groundingChunkIndices": [0, 1, 2],
            },
            {"segment": {"text": "Müller is fit."}, "groundingChunkIndices": [1]},
            {"segment": {"text": "Not in the answer."}, "groundingChunkIndices": [0]},
        ],
    }
    server = Server(answer({"text": text}, grounding=grounding))

    reply = asyncio.run(client_for(server).generate(request()))

    assert [s.uri for s in reply.sources] == [
        "https://grounding.example/kicker",
        "https://grounding.example/bild",
    ]
    assert reply.sources[1].title == "bild.de"
    (span,) = reply.spans
    assert text[span.start : span.end] == "Kane is out."
    assert span.source_indices == (0, 1)
    assert reply.search_queries == ("Bayern team news",)
    assert reply.search_suggestions_html == "<div class='chips'>Bayern team news</div>"


def test_streaming_reports_thoughts_live_and_joins_the_answer() -> None:
    chunks = [
        {"candidates": [{"content": {"parts": [{"text": "Weighing Kane.", "thought": True}]}}]},
        {"candidates": [{"content": {"parts": [{"text": "Checking rest.", "thought": True}]}}]},
        {"candidates": [{"content": {"parts": [{"text": '{"a": '}]}}]},
        {"candidates": [{"content": {"parts": [{"text": "1}"}]}, "finishReason": "STOP"}]},
    ]
    sse = "".join(f"data: {json.dumps(chunk)}\r\n\r\n" for chunk in chunks)
    server = Server(httpx2.Response(200, text=sse, headers={"content-type": "text/event-stream"}))
    seen: list[str] = []

    async def on_thought(thought: str) -> None:
        seen.append(thought)

    reply = asyncio.run(
        client_for(server).generate(request(include_thoughts=True), on_thought=on_thought)
    )

    assert "streamGenerateContent" in server.requests[-1].url.path
    assert seen == ["Weighing Kane.", "Checking rest."]
    assert reply.text == '{"a": 1}'
    assert reply.thoughts == ("Weighing Kane.", "Checking rest.")


@pytest.mark.parametrize("status", [400, 429, 503])
def test_api_errors_become_gemini_errors(status: int) -> None:
    error = {"error": {"code": status, "message": "nope", "status": "SOME_STATUS"}}
    server = Server(httpx2.Response(status, json=error))

    with pytest.raises(GeminiError, match=str(status)):
        asyncio.run(client_for(server).generate(request()))


def test_rate_limits_are_retried() -> None:
    limited = httpx2.Response(429, json={"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}})
    server = Server(limited, answer({"text": "Hi"}))

    reply = asyncio.run(client_for(server, retry_attempts=2).generate(request()))

    assert reply.text == "Hi"
    assert len(server.requests) == 2


def test_network_failures_become_gemini_errors() -> None:
    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    with pytest.raises(GeminiError, match="could not be reached"):
        asyncio.run(client_for(Server(refuse)).generate(request()))


def test_slow_answers_time_out() -> None:
    async def slow(request: httpx2.Request) -> httpx2.Response:
        await asyncio.sleep(5)
        return answer({"text": "late"})

    http = httpx2.AsyncClient(transport=httpx2.MockTransport(Server(slow)))
    sdk = genai.Client(api_key=API_KEY, http_options=types.HttpOptions(httpx_async_client=http))
    client = GeminiClient(sdk, MODEL, total_timeout_seconds=0.05)

    with pytest.raises(GeminiError, match="too long"):
        asyncio.run(client.generate(request()))


def test_blocked_prompts_raise_with_the_reason() -> None:
    server = Server(httpx2.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}}))

    with pytest.raises(GeminiError, match="blocked: SAFETY"):
        asyncio.run(client_for(server).generate(request()))


def test_answers_cut_short_raise() -> None:
    server = Server(answer({"text": '{"a": '}, finish="MAX_TOKENS"))

    with pytest.raises(GeminiError, match="stopped early"):
        asyncio.run(client_for(server).generate(request()))


def test_answers_with_only_thoughts_raise() -> None:
    server = Server(answer({"text": "Hmm.", "thought": True}))

    with pytest.raises(GeminiError, match="empty"):
        asyncio.run(client_for(server).generate(request()))


def test_a_search_window_must_start_before_it_ends() -> None:
    moment = datetime(2026, 11, 27, 12, tzinfo=UTC)

    with pytest.raises(DomainError):
        SearchWindow(start=moment, end=moment)


class Described(BaseModel):
    home: Inner = Field(description="The home side")


def test_keys_next_to_a_ref_are_kept() -> None:
    server = Server(answer({"text": "{}"}))

    schema = Described.model_json_schema()
    asyncio.run(client_for(server).generate(request(response_schema=schema)))

    home = server.body["generationConfig"]["responseJsonSchema"]["properties"]["home"]
    assert home["description"] == "The home side"
    assert home["properties"]["goals"]["type"] == "integer"


def test_a_dangling_schema_reference_is_a_configuration_error() -> None:
    schema = {"type": "object", "properties": {"a": {"$ref": "#/$defs/Missing"}}}

    with pytest.raises(ConfigurationError, match="no definition"):
        asyncio.run(client_for(Server()).generate(request(response_schema=schema)))


def test_a_repeated_segment_without_an_offset_is_not_guessed() -> None:
    text = "Kane is out. Kane is out."
    second = len(b"Kane is out. ")
    grounding = {
        "groundingChunks": [{"web": {"uri": "https://grounding.example/a", "title": "a"}}],
        "groundingSupports": [
            {"segment": {"text": "Kane is out."}, "groundingChunkIndices": [0]},
            {
                "segment": {"startIndex": second, "text": "Kane is out."},
                "groundingChunkIndices": [0],
            },
        ],
    }
    server = Server(answer({"text": text}, grounding=grounding))

    reply = asyncio.run(client_for(server).generate(request()))

    (span,) = reply.spans
    assert span.start == len("Kane is out. ")
