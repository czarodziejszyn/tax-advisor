"""Thin wrapper over the Langfuse SDK.

Keeps the rest of the code independent of SDK version churn, and makes tracing a no-op when
Langfuse keys are not configured (local dev, tests, CI).
"""

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from app.config import get_settings

log = logging.getLogger(__name__)


def _bootstrap_env() -> None:
    """`@observe` resolves its client from environment variables, while our settings may come from a .env
    file. Export them before the SDK is imported so every code path sees the same configuration."""
    s = get_settings()
    os.environ.setdefault("LANGFUSE_TRACING_ENABLED", "true" if s.tracing_enabled else "false")
    if s.tracing_enabled:
        os.environ.setdefault("LANGFUSE_PUBLIC_KEY", s.langfuse_public_key)
        os.environ.setdefault("LANGFUSE_SECRET_KEY", s.langfuse_secret_key)
        os.environ.setdefault("LANGFUSE_HOST", s.langfuse_host)
        os.environ.setdefault("LANGFUSE_BASE_URL", s.langfuse_host)


_bootstrap_env()

from langfuse import Langfuse, observe, propagate_attributes  # noqa: E402

if not get_settings().tracing_enabled:
    # Set after import: the SDK configures its logger on import. Silences "no public_key" warnings.
    logging.getLogger("langfuse").setLevel(logging.ERROR)

__all__ = [
    "observe",
    "propagate_attributes",
    "get_langfuse",
    "generation",
    "current_trace_id",
    "score",
    "update_current_span",
    "flush",
]


@lru_cache(maxsize=1)
def get_langfuse() -> Langfuse:
    """Initialise the singleton client. `observe` and `get_client()` reuse it afterwards."""
    s = get_settings()
    return Langfuse(
        public_key=s.langfuse_public_key or None,
        secret_key=s.langfuse_secret_key or None,
        host=s.langfuse_host,
        tracing_enabled=s.tracing_enabled,
    )


class _NullObservation:
    def update(self, **_: Any) -> None:
        pass


@contextmanager
def generation(name: str, *, model: str, input: Any, **kwargs: Any) -> Iterator[Any]:
    """Record an LLM call. Usage: `with generation(...) as g: ...; g.update(output=..., usage_details=...)`."""
    if not get_settings().tracing_enabled:
        yield _NullObservation()
        return
    with get_langfuse().start_as_current_observation(
        name=name, as_type="generation", model=model, input=input, **kwargs
    ) as obs:
        yield obs


def update_current_span(**kwargs: Any) -> None:
    """Attach input/output/metadata to the innermost `@observe` span (no-op without Langfuse)."""
    if get_settings().tracing_enabled:
        get_langfuse().update_current_span(**kwargs)


def current_trace_id() -> str | None:
    if not get_settings().tracing_enabled:
        return None
    return get_langfuse().get_current_trace_id()


def score(trace_id: str, name: str, value: float | str, comment: str | None = None, **kwargs: Any) -> None:
    if not get_settings().tracing_enabled:
        log.debug("tracing disabled; dropping score %s=%s for %s", name, value, trace_id)
        return
    get_langfuse().create_score(trace_id=trace_id, name=name, value=value, comment=comment, **kwargs)


def flush() -> None:
    if get_settings().tracing_enabled:
        get_langfuse().flush()
