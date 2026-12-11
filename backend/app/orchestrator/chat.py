"""Answer pipeline: retrieve → prompt → LLM with calculator tools (loop) → citations → numeric guardrail."""

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.guardrails.input_guard import GuardDecision, classify
from app.guardrails.legal_refs import RefCheck, check_legal_refs, source_ref
from app.guardrails.numbers import NumericCheck, check_numbers
from app.guardrails.pii import redact
from app.llm.client import StreamResult, stream_chat
from app.observability.tracing import (
    current_trace_id,
    observe,
    propagate_attributes,
    score,
    update_current_span,
)
from app.orchestrator.prompts import DISCLAIMER, NO_SOURCES_ANSWER, PROMPT_VERSION, build_messages
from app.retrieval.search import RetrievedChunk, retrieve
from app.tools.registry import llm_tools, run_tool

_CITATION_RE = re.compile(r"\[(\d{1,2})\]")
MAX_TOOL_ROUNDS = 3  # LLM turns that may call tools; the next turn must answer

LEGAL_REF_WARNING = (
    "Uwaga: w odpowiedzi powołano przepisy, których nie ma wśród znalezionych źródeł: {refs}. "
    "Zweryfikuj je przed zastosowaniem."
)
PII_WARNING = (
    "Usunięto z pytania dane osobowe ({types}) — nie są potrzebne do odpowiedzi i nie zostały przekazane "
    "do modelu językowego."
)
PII_LABELS = {
    "PESEL": "PESEL",
    "NIP": "NIP",
    "IBAN": "numer konta",
    "EMAIL": "e-mail",
    "TELEFON": "telefon",
    "DOWOD": "numer dowodu",
}

NUMERIC_WARNING = (
    "Uwaga: nie udało się potwierdzić w przepisach ani w wynikach kalkulatora następujących liczb: {nums}. "
    "Traktuj je z ostrożnością."
)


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
class ToolCall:
    name: str
    arguments: dict
    result: dict


@dataclass
class ChatEvent:
    type: Literal["sources", "token", "tool_call", "tool_result", "done"]
    data: Any


@dataclass
class ChatResult:
    answer: str = ""
    sources: list[Source] = field(default_factory=list)
    cited_numbers: list[int] = field(default_factory=list)
    invalid_citations: list[int] = field(default_factory=list)  # [n] not matching any source
    tool_calls: list[ToolCall] = field(default_factory=list)
    numeric_check: NumericCheck | None = None
    legal_ref_check: RefCheck | None = None
    warnings: list[str] = field(default_factory=list)
    pii_redacted: dict[str, int] = field(default_factory=dict)  # label -> count
    guard: GuardDecision | None = None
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


@observe(name="tool", as_type="tool", capture_input=False, capture_output=False)
async def _execute_tool(name: str, arguments: str) -> ToolCall:
    try:
        args = json.loads(arguments) if arguments else {}
    except json.JSONDecodeError:
        args = {}
    result = run_tool(name, arguments or "{}")
    update_current_span(
        name=f"tool:{name}", input=args, output=result, level="WARNING" if "error" in result else "DEFAULT"
    )
    return ToolCall(name=name, arguments=args, result=result)


@observe(name="numeric-guardrail", as_type="guardrail", capture_input=False, capture_output=False)
async def _check_numbers(
    answer: str, question: str, sources: list[Source], calls: list[ToolCall]
) -> NumericCheck:
    check = check_numbers(
        answer, texts=[question, *(s.text for s in sources)], tool_results=[c.result for c in calls]
    )
    update_current_span(
        input={"answer": answer},
        output={"passed": check.passed, "checked": check.checked, "ungrounded": check.ungrounded},
    )
    return check


async def _generate(messages: list[dict], result: ChatResult) -> AsyncIterator[ChatEvent]:
    """LLM ↔ tools loop. Text deltas of every turn are streamed and form the answer."""
    tools = llm_tools()
    for round_no in range(MAX_TOOL_ROUNDS + 1):
        stream = StreamResult()
        allow_tools = round_no < MAX_TOOL_ROUNDS
        async for delta in stream_chat(
            messages,
            name="answer" if round_no == 0 else f"answer-round-{round_no}",
            result=stream,
            metadata={"prompt_version": PROMPT_VERSION},
            **({"tools": tools} if allow_tools else {}),
        ):
            result.answer += delta
            yield ChatEvent("token", delta)
        for k, v in stream.usage.items():
            result.usage[k] = result.usage.get(k, 0) + v

        if not stream.tool_calls:
            return
        messages.append(stream.assistant_message())
        for tc in stream.tool_calls:
            yield ChatEvent("tool_call", {"name": tc["name"], "arguments": tc["arguments"]})
            call = await _execute_tool(tc["name"], tc["arguments"])
            result.tool_calls.append(call)
            yield ChatEvent("tool_result", {"name": call.name, "result": call.result})
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "name": tc["name"],
                    "content": json.dumps(call.result, ensure_ascii=False),
                }
            )


def _redact_inputs(
    question: str, history: list[dict] | None, result: ChatResult
) -> tuple[str, list[dict] | None]:
    r = redact(question)
    found = dict(r.found)
    clean_history = None
    if history:
        clean_history = []
        for m in history:
            hr = redact(m.get("content", ""))
            for k, v in hr.found.items():
                found[k] = found.get(k, 0) + v
            clean_history.append({**m, "content": hr.text})
    result.pii_redacted = found
    if found:
        result.warnings.append(
            PII_WARNING.format(types=", ".join(PII_LABELS.get(k, k) for k in sorted(found)))
        )
    return r.text, clean_history


@observe(name="chat", capture_input=False, capture_output=False)
async def answer_stream(
    session: AsyncSession,
    question: str,
    *,
    history: list[dict] | None = None,
    session_id: str | None = None,
    result: ChatResult | None = None,
) -> AsyncIterator[ChatEvent]:
    """Stream events: `sources`, then `token` / `tool_call` / `tool_result` (interleaved), then `done`."""
    result = result or ChatResult()
    # PII never leaves this function unredacted: not to retrieval, the LLM, nor the trace.
    question, history = _redact_inputs(question, history, result)
    with propagate_attributes(
        session_id=session_id, metadata={"prompt_version": PROMPT_VERSION}, trace_name="chat"
    ):
        result.trace_id = current_trace_id()
        if result.pii_redacted and result.trace_id:
            score(result.trace_id, "pii_redacted", 1.0, comment=", ".join(sorted(result.pii_redacted)))
        result.guard = await classify(question)
        if result.trace_id:
            score(
                result.trace_id,
                "input_guard",
                result.guard.label.value,
                data_type="CATEGORICAL",
                comment=result.guard.reason,
            )
        if result.guard.response:  # refused or small talk: no retrieval, no LLM
            result.answer = result.guard.response
            yield ChatEvent("sources", [])
            yield ChatEvent("token", result.answer)
            update_current_span(
                input={"question": question},
                output=result.answer,
                metadata={"guard": result.guard.label.value},
            )
            yield ChatEvent("done", result)
            return

        chunks = await retrieve(session, question)
        result.sources = _to_sources(chunks)
        yield ChatEvent("sources", result.sources)

        if not chunks:
            result.answer = NO_SOURCES_ANSWER
            yield ChatEvent("token", NO_SOURCES_ANSWER)
        else:
            async for ev in _generate(build_messages(question, chunks, history), result):
                yield ev

        result.cited_numbers, result.invalid_citations = parse_citations(result.answer, len(result.sources))
        for src in result.sources:
            src.cited = src.n in result.cited_numbers

        result.numeric_check = await _check_numbers(
            result.answer, question, result.sources, result.tool_calls
        )
        if not result.numeric_check.passed:
            result.warnings.append(NUMERIC_WARNING.format(nums=", ".join(result.numeric_check.ungrounded)))
        result.legal_ref_check = check_legal_refs(
            result.answer,
            sources=[source_ref(src.document_key, src.ref_path) for src in result.sources],
            texts=[question, *(z for c in result.tool_calls for z in c.result.get("zrodla", []))],
        )
        if not result.legal_ref_check.passed:
            result.warnings.append(
                LEGAL_REF_WARNING.format(refs=", ".join(result.legal_ref_check.unverified))
            )
        if result.trace_id:
            score(
                result.trace_id,
                "legal_refs_grounded",
                float(result.legal_ref_check.passed),
                comment=", ".join(result.legal_ref_check.unverified) or None,
            )
        if result.trace_id:
            score(
                result.trace_id,
                "numeric_grounding",
                float(result.numeric_check.passed),
                comment=", ".join(result.numeric_check.ungrounded) or None,
            )

        update_current_span(
            input={"question": question, "history_len": len(history or [])},
            output=result.answer,
            metadata={
                "cited": [result.sources[n - 1].ref_label for n in result.cited_numbers],
                "invalid_citations": result.invalid_citations,
                "tools": [c.name for c in result.tool_calls],
                "ungrounded_numbers": result.numeric_check.ungrounded,
            },
        )
        yield ChatEvent("done", result)


async def answer(session: AsyncSession, question: str, **kwargs: Any) -> ChatResult:
    """Non-streaming convenience wrapper (evals, JSON API)."""
    result = ChatResult()
    async for _ in answer_stream(session, question, result=result, **kwargs):
        pass
    return result
