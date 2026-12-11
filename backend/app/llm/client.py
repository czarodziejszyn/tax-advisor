"""LLM calls via LiteLLM (provider-agnostic), traced as Langfuse generations."""

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import litellm

from app.config import get_settings
from app.observability.tracing import generation

litellm.drop_params = True  # ignore params a provider doesn't support instead of failing
litellm.suppress_debug_info = True  # no "Give Feedback / Get Help" banners on every handled error

log = logging.getLogger(__name__)

RETRYABLE = (
    litellm.RateLimitError,
    litellm.ServiceUnavailableError,  # includes MidStreamFallbackError (errors while opening a stream)
    litellm.Timeout,
    litellm.InternalServerError,
)
MAX_ATTEMPTS = 5  # backoff 2s, 6s, 18s, 54s: outlasts a per-minute token window
_DAILY_QUOTA_RE = re.compile(r"per ?day|PerDay", re.IGNORECASE)


class LLMQuotaExhausted(RuntimeError):
    """The provider's daily quota is used up; retrying within minutes won't help."""


def _is_daily_quota(e: Exception) -> bool:
    return isinstance(e, litellm.RateLimitError | litellm.ServiceUnavailableError) and bool(
        _DAILY_QUOTA_RE.search(str(e))
    )


async def _with_retry(call: Callable[[], Awaitable[Any]]) -> Any:
    """Retry transient provider errors (429 per-minute limits, 503 overload) with exponential backoff.
    Daily quota errors are raised immediately as LLMQuotaExhausted."""
    delay = 2.0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return await call()
        except RETRYABLE as e:
            if _is_daily_quota(e):
                raise LLMQuotaExhausted(str(e)[:500]) from e
            if attempt == MAX_ATTEMPTS:
                raise
            log.warning(
                "LLM %s (attempt %d/%d), retrying in %.0fs", type(e).__name__, attempt, MAX_ATTEMPTS, delay
            )
            await asyncio.sleep(delay)
            delay *= 3
    raise AssertionError("unreachable")


async def acompletion_with_retry(**kwargs: Any) -> Any:
    return await _with_retry(lambda: litellm.acompletion(**kwargs))


async def _open_stream(**kwargs: Any) -> tuple[Any, Any]:
    """Open a stream and read its first chunk, retrying both: providers such as Gemini report quota errors
    only when the first chunk is read. Nothing has been yielded yet, so retrying cannot duplicate output."""

    async def attempt():
        response = await litellm.acompletion(**kwargs)
        try:
            first = await response.__anext__()
        except StopAsyncIteration:
            first = None
        return response, first

    return await _with_retry(attempt)


@dataclass
class StreamResult:
    """Filled in while streaming; complete after the iterator is exhausted."""

    text: str = ""
    usage: dict[str, int] = field(default_factory=dict)
    model: str = ""
    tool_calls: list[dict] = field(default_factory=list)  # [{"id", "name", "arguments"}]

    def assistant_message(self) -> dict:
        """The assistant turn to append to the conversation before tool results."""
        msg: dict = {"role": "assistant", "content": self.text or None}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": tc["id"],
                    "type": "function",
                    "function": {"name": tc["name"], "arguments": tc["arguments"]},
                }
                for tc in self.tool_calls
            ]
        return msg


def accumulate_tool_calls(acc: dict[int, dict], deltas: Any) -> None:
    """Merge streamed tool-call fragments (OpenAI delta format, which LiteLLM normalises all providers to):
    the first fragment of each call carries id and name, later ones append to the JSON arguments."""
    for d in deltas or []:
        idx = getattr(d, "index", None)
        idx = len(acc) if idx is None else idx
        slot = acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
        if getattr(d, "id", None):
            slot["id"] = d.id
        fn = getattr(d, "function", None)
        if fn is not None:
            if getattr(fn, "name", None):
                slot["name"] = fn.name
            if getattr(fn, "arguments", None):
                slot["arguments"] += fn.arguments


def _usage(chunk_or_resp: Any) -> dict[str, int]:
    u = getattr(chunk_or_resp, "usage", None)
    if not u:
        return {}
    return {"input": u.prompt_tokens or 0, "output": u.completion_tokens or 0}


async def stream_chat(
    messages: list[dict], *, name: str, result: StreamResult, metadata: dict | None = None, **params: Any
) -> AsyncIterator[str]:
    """Yield text deltas; `result` holds the full text, tool calls and token usage when the stream ends.
    Pass `tools=[...]` to enable function calling."""
    s = get_settings()
    model = params.pop("model", s.llm_model)
    call_params = {"temperature": s.llm_temperature, "max_tokens": s.llm_max_tokens, **params}
    result.model = model
    with generation(name, model=model, input=messages, model_parameters=call_params, metadata=metadata) as g:
        response, first_chunk = await _open_stream(
            model=model, messages=messages, stream=True, stream_options={"include_usage": True}, **call_params
        )

        async def chunks():
            if first_chunk is not None:
                yield first_chunk
            async for c in response:
                yield c

        first = True
        calls: dict[int, dict] = {}
        async for chunk in chunks():
            if chunk.choices:
                accumulate_tool_calls(calls, getattr(chunk.choices[0].delta, "tool_calls", None))
                delta = chunk.choices[0].delta.content or ""
                if delta:
                    if first:
                        g.update(completion_start_time=_now())
                        first = False
                    result.text += delta
                    yield delta
            if usage := _usage(chunk):
                result.usage = usage
        result.tool_calls = [
            {**c, "id": c["id"] or f"call_{i}"} for i, c in sorted(calls.items()) if c["name"]
        ]
        g.update(
            output={"text": result.text, "tool_calls": result.tool_calls}
            if result.tool_calls
            else result.text,
            usage_details=result.usage or None,
        )


async def complete(messages: list[dict], *, name: str, metadata: dict | None = None, **params: Any) -> str:
    """Non-streaming call (judges, classifiers)."""
    s = get_settings()
    model = params.pop("model", s.llm_model)
    call_params = {"temperature": s.llm_temperature, "max_tokens": s.llm_max_tokens, **params}
    with generation(name, model=model, input=messages, model_parameters=call_params, metadata=metadata) as g:
        resp = await acompletion_with_retry(model=model, messages=messages, **call_params)
        text = resp.choices[0].message.content or ""
        g.update(output=text, usage_details=_usage(resp) or None)
    return text


def _now():
    from datetime import UTC, datetime

    return datetime.now(UTC)
