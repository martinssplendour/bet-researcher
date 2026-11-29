"""The Gemini adapter: the only module that imports the google-genai SDK.

It builds each request (system instruction, thought summaries, Google Search limited to a date
window, JSON schema, images), turns SDK and network failures into GeminiError, and converts
responses into GeminiReply, with Google's sources and grounded spans resolved to character
offsets in the answer.
"""

import asyncio
from collections.abc import Mapping, Sequence

import httpx2
from google import genai
from google.genai import errors, types

from bet_researcher.core.errors import ConfigurationError
from bet_researcher.core.settings import Settings
from bet_researcher.integrations.gemini_types import (
    GeminiError,
    GeminiReply,
    GeminiRequest,
    GroundedSpan,
    GroundingSource,
    ThoughtCallback,
)

ATTEMPT_TIMEOUT_SECONDS = 90
TOTAL_TIMEOUT_SECONDS = 240.0
RETRY_ATTEMPTS = 3
RETRY_INITIAL_DELAY_SECONDS = 1.0
RETRY_MAX_DELAY_SECONDS = 8.0
RETRY_STATUS_CODES = (408, 429, 500, 502, 503, 504)
_DEFS_PREFIX = "#/$defs/"


class GeminiClient:
    """A GeminiGateway backed by the google-genai SDK."""

    def __init__(
        self,
        sdk: genai.Client,
        model: str,
        total_timeout_seconds: float = TOTAL_TIMEOUT_SECONDS,
    ) -> None:
        self._sdk = sdk
        self._model = model
        self._total_timeout = total_timeout_seconds

    async def generate(
        self, request: GeminiRequest, on_thought: ThoughtCallback | None = None
    ) -> GeminiReply:
        config = _config_for(request)
        contents: list[types.PartUnion] = [request.prompt]
        contents.extend(
            types.Part.from_bytes(data=image.data, mime_type=image.mime_type)
            for image in request.images
        )
        try:
            async with asyncio.timeout(self._total_timeout):
                if on_thought is not None:
                    return await self._stream(contents, config, on_thought)
                response = await self._sdk.aio.models.generate_content(
                    model=self._model, contents=contents, config=config
                )
                return _reply_from((response,))
        except errors.APIError as error:
            raise GeminiError(f"Gemini returned an error: {error}.") from error
        except httpx2.HTTPError as error:
            raise GeminiError(f"Gemini could not be reached ({type(error).__name__}).") from error
        except TimeoutError as error:
            raise GeminiError("Gemini took too long to answer.") from error

    async def close(self) -> None:
        """Close the SDK's asynchronous transport at application shutdown."""
        await self._sdk.aio.aclose()

    async def _stream(
        self,
        contents: list[types.PartUnion],
        config: types.GenerateContentConfig,
        on_thought: ThoughtCallback,
    ) -> GeminiReply:
        chunks: list[types.GenerateContentResponse] = []
        stream = await self._sdk.aio.models.generate_content_stream(
            model=self._model, contents=contents, config=config
        )
        async for chunk in stream:
            for thought in _texts(chunk.candidates, thoughts=True):
                await on_thought(thought)
            chunks.append(chunk)
        return _reply_from(chunks)


def build_gemini_client(
    settings: Settings,
    http_client: httpx2.AsyncClient | None = None,
    retry_attempts: int = RETRY_ATTEMPTS,
) -> GeminiClient:
    """Create the client from settings, with retries on rate limits and server errors."""
    options = types.HttpOptions(
        timeout=ATTEMPT_TIMEOUT_SECONDS * 1000,
        retry_options=types.HttpRetryOptions(
            attempts=retry_attempts,
            initial_delay=RETRY_INITIAL_DELAY_SECONDS,
            max_delay=RETRY_MAX_DELAY_SECONDS,
            http_status_codes=list(RETRY_STATUS_CODES),
        ),
        httpx_async_client=http_client,
    )
    sdk = genai.Client(api_key=settings.gemini_api_key.get_secret_value(), http_options=options)
    return GeminiClient(sdk, settings.gemini_model)


def _config_for(request: GeminiRequest) -> types.GenerateContentConfig:
    schema = request.response_schema
    window = request.search
    return types.GenerateContentConfig(
        system_instruction=request.system_instruction,
        thinking_config=types.ThinkingConfig(
            thinking_level=getattr(types.ThinkingLevel, request.thinking_level.upper()),
            include_thoughts=request.include_thoughts,
        ),
        tools=(
            [
                types.Tool(
                    google_search=types.GoogleSearch(
                        time_range_filter=types.Interval(
                            start_time=window.start, end_time=window.end
                        )
                    )
                )
            ]
            if window is not None
            else None
        ),
        response_mime_type="application/json" if schema is not None else None,
        response_json_schema=_inline_refs(schema) if schema is not None else None,
    )


def _inline_refs(schema: Mapping[str, object]) -> object:
    """Replace local `$ref`s with their definitions so the schema is self-contained.

    Pydantic puts nested models under `$defs`; a flat schema is the safest form for Gemini.
    Keys next to a `$ref` (such as a description) are kept. Our schemas are not recursive.
    """
    definitions = schema.get("$defs", {})
    if not isinstance(definitions, Mapping):
        raise ConfigurationError("A response schema's $defs must be an object.")

    def resolve(node: object) -> object:
        if isinstance(node, Mapping):
            ref = node.get("$ref")
            siblings = {k: resolve(v) for k, v in node.items() if k not in ("$ref", "$defs")}
            if not isinstance(ref, str):
                return siblings
            name = ref.removeprefix(_DEFS_PREFIX)
            if not ref.startswith(_DEFS_PREFIX) or name not in definitions:
                raise ConfigurationError(f"Response schema reference {ref} has no definition.")
            resolved = resolve(definitions[name])
            return {**resolved, **siblings} if isinstance(resolved, Mapping) else resolved
        if isinstance(node, list):
            return [resolve(item) for item in node]
        return node

    return resolve(schema)


def _reply_from(responses: Sequence[types.GenerateContentResponse]) -> GeminiReply:
    candidates = [candidate for r in responses for candidate in (r.candidates or [])]
    if not candidates:
        raise GeminiError(f"Gemini gave no answer{_block_note(responses)}.")
    finish = candidates[-1].finish_reason
    if finish is not None and finish != types.FinishReason.STOP:
        raise GeminiError(f"Gemini stopped early ({finish.value}).")
    text = "".join(_texts(candidates, thoughts=False))
    if not text.strip():
        raise GeminiError("Gemini returned an empty answer.")
    metadata = next(
        (c.grounding_metadata for c in reversed(candidates) if c.grounding_metadata), None
    )
    sources, spans, queries, suggestions = _grounding(metadata, text)
    return GeminiReply(
        text=text,
        thoughts=tuple(_texts(candidates, thoughts=True)),
        sources=sources,
        spans=spans,
        search_queries=queries,
        search_suggestions_html=suggestions,
        model_version=next((r.model_version for r in reversed(responses) if r.model_version), None),
    )


def _texts(candidates: Sequence[types.Candidate] | None, *, thoughts: bool) -> list[str]:
    """Answer text parts (thoughts=False) or thought-summary parts (thoughts=True), in order."""
    return [
        part.text
        for candidate in candidates or []
        if candidate.content is not None
        for part in candidate.content.parts or []
        if part.text and bool(part.thought) is thoughts
    ]


def _block_note(responses: Sequence[types.GenerateContentResponse]) -> str:
    for response in responses:
        feedback = response.prompt_feedback
        if feedback is not None and feedback.block_reason is not None:
            return f" (blocked: {feedback.block_reason.value})"
    return ""


def _grounding(
    metadata: types.GroundingMetadata | None, text: str
) -> tuple[tuple[GroundingSource, ...], tuple[GroundedSpan, ...], tuple[str, ...], str | None]:
    if metadata is None:
        return (), (), (), None
    sources: list[GroundingSource] = []
    new_index: dict[int, int] = {}
    for original, chunk in enumerate(metadata.grounding_chunks or []):
        web = chunk.web
        if web is None or not web.uri:
            continue
        new_index[original] = len(sources)
        sources.append(GroundingSource(web.uri, web.title or web.domain or web.uri, web.domain))
    spans = tuple(
        span
        for support in metadata.grounding_supports or []
        if (span := _span(support, text, new_index)) is not None
    )
    entry_point = metadata.search_entry_point
    return (
        tuple(sources),
        spans,
        tuple(metadata.web_search_queries or []),
        entry_point.rendered_content if entry_point is not None else None,
    )


def _span(
    support: types.GroundingSupport, text: str, new_index: Mapping[int, int]
) -> GroundedSpan | None:
    segment = support.segment
    if segment is None or not segment.text:
        return None
    indices = tuple(
        new_index[index] for index in support.grounding_chunk_indices or [] if index in new_index
    )
    start = _locate(text, segment.text, segment.start_index)
    if not indices or start is None:
        return None
    return GroundedSpan(start, start + len(segment.text), indices)


def _locate(text: str, segment_text: str, byte_start: int | None) -> int | None:
    """Find a segment in the answer. Google gives byte offsets; Python strings use characters.

    Without a usable offset, a segment is placed only if its text occurs exactly once.
    """
    if byte_start is not None:
        char_start = len(text.encode("utf-8")[:byte_start].decode("utf-8", errors="ignore"))
        if text.startswith(segment_text, char_start):
            return char_start
    found = text.find(segment_text)
    if found < 0 or text.find(segment_text, found + 1) >= 0:
        return None
    return found
