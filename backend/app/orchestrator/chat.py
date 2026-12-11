"""Answer pipeline: retrieve → prompt → stream LLM → resolve citations.

Phase 1 is a single retrieval + generation pass. Guardrails and calculator tools plug in here later.
"""

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.llm.client import StreamResult, stream_chat
from app.observability.tracing import current_trace_id, observe, propagate_attributes, update_current_span
from app.orchestrator.prompts import DISCLAIMER, NO_SOURCES_ANSWER, PROMPT_VERSION, build_messages
from app.retrieval.search import RetrievedChunk, retrieve

_CITATION_RE = re.compile(r"\[(\d{1,2})\]")


@dataclass
class Source:
    n: int  # citation number used in the answer, [n]
    chunk_id: int
    ref_label: str
    text: str
    document_title: str
    url: str | None
    document_key: str = ""
    ref_path: dict = field(default_factory=dict)
    cited: bool = False


@dataclass
class ChatEvent:
    type: Literal["sources", "token", "done"]
    data: Any


@dataclass
class ChatResult:
    answer: str = ""
    sources: list[Source] = field(default_factory=list)
    cited_numbers: list[int] = field(default_factory=list)
    invalid_citations: list[int] = field(default_factory=list)  # [n] not matching any source
    disclaimer: str = DISCLAIMER
    trace_id: str | None = None
    usage: dict[str, int] = field(default_factory=dict)


def parse_citations(answer: str, n_sources: int) -> tuple[list[int], list[int]]:
    """Return (valid, invalid) citation numbers in order of first appearance."""
    seen = list(dict.fromkeys(int(n) for n in _CITATION_RE.findall(answer)))
    return [n for n in seen if 1 <= n <= n_sources], [n for n in seen if not 1 <= n <= n_sources]


def _to_sources(chunks: list[RetrievedChunk]) -> list[Source]:
    return [
        Source(
            n=i,
            chunk_id=c.chunk_id,
            ref_label=c.ref_label,
            text=c.text,
            document_title=c.document_title,
            url=c.document_url,
            document_key=c.document_key,
            ref_path=c.ref_path,
        )
        for i, c in enumerate(chunks, start=1)
    ]


@observe(name="chat", capture_input=False, capture_output=False)
async def answer_stream(
    session: AsyncSession,
    question: str,
    *,
    history: list[dict] | None = None,
    session_id: str | None = None,
    result: ChatResult | None = None,
) -> AsyncIterator[ChatEvent]:
    """Stream events: one `sources`, many `token`, one `done` (carrying the ChatResult)."""
    result = result or ChatResult()
    with propagate_attributes(
        session_id=session_id, metadata={"prompt_version": PROMPT_VERSION}, trace_name="chat"
    ):
        result.trace_id = current_trace_id()
        chunks = await retrieve(session, question)
        result.sources = _to_sources(chunks)
        yield ChatEvent("sources", result.sources)

        if not chunks:
            result.answer = NO_SOURCES_ANSWER
            yield ChatEvent("token", NO_SOURCES_ANSWER)
        else:
            stream = StreamResult()
            async for delta in stream_chat(
                build_messages(question, chunks, history),
                name="answer",
                result=stream,
                metadata={"prompt_version": PROMPT_VERSION},
            ):
                yield ChatEvent("token", delta)
            result.answer, result.usage = stream.text, stream.usage

        result.cited_numbers, result.invalid_citations = parse_citations(result.answer, len(result.sources))
        for src in result.sources:
            src.cited = src.n in result.cited_numbers

        update_current_span(
            input={"question": question, "history_len": len(history or [])},
            output=result.answer,
            metadata={
                "cited": [result.sources[n - 1].ref_label for n in result.cited_numbers],
                "invalid_citations": result.invalid_citations,
            },
        )
        yield ChatEvent("done", result)


async def answer(session: AsyncSession, question: str, **kwargs: Any) -> ChatResult:
    """Non-streaming convenience wrapper (evals, JSON API)."""
    result = ChatResult()
    async for _ in answer_stream(session, question, result=result, **kwargs):
        pass
    return result
