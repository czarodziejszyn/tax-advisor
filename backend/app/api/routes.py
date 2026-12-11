import json
import logging
from collections.abc import AsyncIterator
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    ChatRequest,
    ChatResponse,
    FeedbackRequest,
    GuardOut,
    LegalRefCheckOut,
    NumericCheckOut,
    SourceDetail,
    SourceOut,
    ToolCallOut,
)
from app.db.models import Chunk, Document
from app.db.session import get_session
from app.llm.client import LLMQuotaExhausted
from app.observability.tracing import flush, score
from app.orchestrator import chat as chat_pipeline
from app.orchestrator.chat import ChatResult
from app.tools.registry import TOOLS_BY_SLUG, run_tool

log = logging.getLogger(__name__)
router = APIRouter()


@router.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(session: AsyncSession = Depends(get_session)) -> dict:
    chunks = await session.scalar(text("SELECT count(*) FROM chunks"))
    return {"status": "ok", "chunks": chunks}


def _response(result: ChatResult) -> ChatResponse:
    return ChatResponse(
        answer=result.answer,
        sources=[SourceOut(**asdict(s)) for s in result.sources],
        cited=result.cited_numbers,
        invalid_citations=result.invalid_citations,
        tool_calls=[ToolCallOut(**asdict(c)) for c in result.tool_calls],
        numeric_check=NumericCheckOut(**asdict(result.numeric_check)) if result.numeric_check else None,
        legal_ref_check=LegalRefCheckOut(**asdict(result.legal_ref_check))
        if result.legal_ref_check
        else None,
        guard=GuardOut(label=result.guard.label.value, reason=result.guard.reason, source=result.guard.source)
        if result.guard
        else None,
        warnings=result.warnings,
        disclaimer=result.disclaimer,
        trace_id=result.trace_id,
    )


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/api/chat", response_model=ChatResponse)
async def chat(req: ChatRequest, session: AsyncSession = Depends(get_session)):
    """Answer a question. `stream=true` (default) returns Server-Sent Events:
    `sources` (retrieved provisions) → `token` / `tool_call` / `tool_result` (interleaved) →
    `done` (full ChatResponse) | `error`."""
    history = [m.model_dump() for m in req.history]

    if not req.stream:
        try:
            result = await chat_pipeline.answer(
                session, req.question, history=history, session_id=req.session_id
            )
        except LLMQuotaExhausted as e:
            raise HTTPException(503, "Wyczerpano dzienny limit zapytań do modelu językowego.") from e
        return _response(result)

    async def events() -> AsyncIterator[str]:
        try:
            async for ev in chat_pipeline.answer_stream(
                session, req.question, history=history, session_id=req.session_id
            ):
                if ev.type == "sources":
                    yield _sse("sources", [asdict(s) for s in ev.data])
                elif ev.type in ("token", "tool_call", "tool_result"):
                    yield _sse(ev.type, ev.data)
                elif ev.type == "done":
                    yield _sse("done", _response(ev.data).model_dump())
        except LLMQuotaExhausted:
            log.warning("LLM daily quota exhausted")
            yield _sse(
                "error",
                {
                    "code": "quota_exhausted",
                    "message": "Wyczerpano dzienny limit zapytań do modelu językowego. Spróbuj później.",
                },
            )
        except Exception:
            log.exception("chat stream failed")
            yield _sse("error", {"message": "Wystąpił błąd podczas generowania odpowiedzi."})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/api/sources/{chunk_id}", response_model=SourceDetail)
async def source(chunk_id: int, session: AsyncSession = Depends(get_session)) -> SourceDetail:
    row = (await session.execute(select(Chunk, Document).join(Document).where(Chunk.id == chunk_id))).first()
    if row is None:
        raise HTTPException(404, "source not found")
    c, d = row
    return SourceDetail(
        chunk_id=c.id,
        ref_label=c.ref_label,
        chapter=c.chapter,
        text=c.text,
        document_title=d.title,
        document_short_name=d.short_name,
        url=d.url,
        consolidated_as_of=d.consolidated_as_of.isoformat() if d.consolidated_as_of else None,
    )


@router.post("/api/feedback", status_code=204)
async def feedback(req: FeedbackRequest) -> None:
    score(req.trace_id, "user_feedback", float(req.value), comment=req.comment, data_type="NUMERIC")
    flush()


@router.get("/api/calculate")
async def list_calculators() -> list[dict]:
    """Available calculators with their input schemas."""
    return [
        {
            "slug": t.slug,
            "name": t.name,
            "description": t.description,
            "input_schema": t.input_model.model_json_schema(),
        }
        for t in TOOLS_BY_SLUG.values()
    ]


@router.post("/api/calculate/{slug}")
async def calculate(slug: str, payload: dict) -> dict:
    """Run a calculator directly (same code the assistant uses as a tool)."""
    tool = TOOLS_BY_SLUG.get(slug)
    if tool is None:
        raise HTTPException(404, f"unknown calculator: {slug}")
    result = run_tool(tool.name, payload)
    if "error" in result:
        raise HTTPException(422, result)
    return result
