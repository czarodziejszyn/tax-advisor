"""Hybrid retrieval: pgvector (semantic) + full-text over stemmed Polish (lexical) + exact article lookup,
fused with Reciprocal Rank Fusion, optionally reranked with a cross-encoder."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

import litellm
from sqlalchemy import Select, and_, func, literal, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Chunk, Document
from app.llm.embeddings import embed_query
from app.observability.tracing import observe, update_current_span
from app.retrieval.query import AnalyzedQuery, LegalRef, analyze
from app.retrieval.text import tsquery_or

log = logging.getLogger(__name__)

EXACT_REF_WEIGHT = 2.0  # an explicitly cited article is a much stronger signal than similarity
CONCEPT_REF_WEIGHT = 1.0  # curated concept → provision pointers (see retrieval/query.py)


@dataclass
class RetrievedChunk:
    chunk_id: int
    ref_label: str
    ref_path: dict
    text: str
    chapter: str | None
    document_key: str
    document_title: str
    document_url: str | None
    consolidated_as_of: date | None
    score: float = 0.0
    ranks: dict[str, int] = field(default_factory=dict)  # retriever name -> 1-based rank


def rrf_fuse(
    rankings: dict[str, list[int]], *, k: int = 60, weights: dict[str, float] | None = None
) -> list[tuple[int, float, dict[str, int]]]:
    """Reciprocal Rank Fusion. `rankings` maps retriever name -> ids in rank order.
    Returns (id, score, {retriever: rank}) sorted by score desc."""
    weights = weights or {}
    scores: dict[int, float] = {}
    ranks: dict[int, dict[str, int]] = {}
    for name, ids in rankings.items():
        w = weights.get(name, 1.0)
        for rank, cid in enumerate(ids, start=1):
            scores[cid] = scores.get(cid, 0.0) + w / (k + rank)
            ranks.setdefault(cid, {})[name] = rank
    return sorted(((cid, s, ranks[cid]) for cid, s in scores.items()), key=lambda t: -t[1])


def _validity_filter(as_of: date | None):
    if as_of is None:
        return Document.valid_to.is_(None)
    return and_(
        or_(Document.valid_from.is_(None), Document.valid_from <= as_of),
        or_(Document.valid_to.is_(None), Document.valid_to > as_of),
    )


def _base(as_of: date | None, acts: list[str]) -> Select:
    stmt = select(Chunk.id).join(Document).where(_validity_filter(as_of))
    if acts:
        stmt = stmt.where(Document.key.in_(acts))
    return stmt


async def _vector_search(
    session: AsyncSession, query_vec: list[float], *, limit: int, as_of, acts
) -> list[int]:
    await session.execute(text("SET LOCAL hnsw.ef_search = 100"))
    stmt = (
        _base(as_of, acts)
        .where(Chunk.embedding.is_not(None))
        .order_by(Chunk.embedding.cosine_distance(query_vec))
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())


async def _lexical_search(session: AsyncSession, lexical_text: str, *, limit: int, as_of, acts) -> list[int]:
    q = tsquery_or(lexical_text)
    if not q:
        return []
    tsq = func.to_tsquery("simple", literal(q))
    stmt = (
        _base(as_of, acts)
        .where(Chunk.search_tsv.op("@@")(tsq))
        # normalisation 1: divide by 1 + log(length), so long chunks don't win by size alone
        .order_by(func.ts_rank_cd(Chunk.search_tsv, tsq, 1).desc())
        .limit(limit)
    )
    return list((await session.scalars(stmt)).all())


async def _exact_ref_search(
    session: AsyncSession, refs: list[LegalRef], *, as_of, acts, limit: int = 10
) -> list[int]:
    ids: list[int] = []
    for ref in refs:
        stmt = _base(as_of, [ref.act] if ref.act else acts).where(Chunk.article == ref.art)
        if ref.ust:
            stmt = stmt.where(or_(Chunk.ref_path["ust"].astext == ref.ust, Chunk.ref_path["ust"].is_(None)))
        if ref.pkt:
            stmt = stmt.where(or_(Chunk.ref_path["pkt"].astext == ref.pkt, Chunk.ref_path["pkt"].is_(None)))
        for cid in (await session.scalars(stmt.order_by(Chunk.ordinal).limit(limit))).all():
            if cid not in ids:
                ids.append(cid)
    return ids[:limit]


async def _load(session: AsyncSession, ids: list[int]) -> dict[int, RetrievedChunk]:
    if not ids:
        return {}
    rows = await session.execute(select(Chunk, Document).join(Document).where(Chunk.id.in_(ids)))
    return {
        c.id: RetrievedChunk(
            chunk_id=c.id,
            ref_label=c.ref_label,
            ref_path=c.ref_path,
            text=c.text,
            chapter=c.chapter,
            document_key=d.key,
            document_title=d.title,
            document_url=d.url,
            consolidated_as_of=d.consolidated_as_of,
        )
        for c, d in rows.all()
    }


@lru_cache(maxsize=1)
def _local_cross_encoder(name: str):
    from sentence_transformers import CrossEncoder

    return CrossEncoder(name, device="cpu", max_length=512)


def _local_rerank_scores(name: str, query: str, docs: list[str]) -> list[float]:
    return [float(x) for x in _local_cross_encoder(name).predict([(query, d) for d in docs], batch_size=16)]


async def _rerank(query: str, chunks: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
    """Cross-encoder rerank: `local/<huggingface-id>` runs in-process (sentence-transformers), anything else
    goes through LiteLLM (e.g. `cohere/rerank-v3.5`)."""
    model = get_settings().rerank_model
    docs = [f"{c.ref_label}\n{c.text}" for c in chunks]
    if model.startswith("local/"):
        scores = await asyncio.to_thread(_local_rerank_scores, model.removeprefix("local/"), query, docs)
        order = sorted(range(len(chunks)), key=lambda i: -scores[i])[:top_k]
        results = [(i, scores[i]) for i in order]
    else:
        resp = await litellm.arerank(model=model, query=query, documents=docs, top_n=top_k)
        results = [(r["index"], float(r["relevance_score"])) for r in resp.results]
    out = []
    for idx, score in results:
        c = chunks[idx]
        c.score = score
        c.ranks["rerank"] = len(out) + 1
        out.append(c)
    return out


@observe(name="retrieve", as_type="retriever", capture_input=False, capture_output=False)
async def retrieve(
    session: AsyncSession,
    question: str,
    *,
    top_k: int | None = None,
    as_of: date | None = None,
    acts: list[str] | None = None,
    analyzed: AnalyzedQuery | None = None,
) -> list[RetrievedChunk]:
    """`acts` restricts the search to given document keys; by default acts hinted in the question are used
    (e.g. "ryczałt" → ustawa o ryczałcie), or all acts if none."""
    s = get_settings()
    top_k = top_k or s.retrieval_top_k
    q = analyzed or analyze(question)
    if acts is not None:
        q.acts = acts
    n = s.retrieval_candidates

    enabled = s.retriever_set
    rankings: dict[str, list[int]] = {}
    if "vector" in enabled:
        query_vec = await embed_query(q.text)
        rankings["vector"] = await _vector_search(session, query_vec, limit=n, as_of=as_of, acts=q.acts)
    if "lexical" in enabled:
        rankings["lexical"] = await _lexical_search(
            session, q.lexical_text, limit=n, as_of=as_of, acts=q.acts
        )
    if q.refs and "exact_ref" in enabled:
        rankings["exact_ref"] = await _exact_ref_search(session, q.refs, as_of=as_of, acts=q.acts)
    if q.concept_refs and "concept_ref" in enabled:
        rankings["concept_ref"] = await _exact_ref_search(
            session, q.concept_refs, as_of=as_of, acts=acts if acts is not None else []
        )

    fused = rrf_fuse(
        rankings, k=s.rrf_k, weights={"exact_ref": EXACT_REF_WEIGHT, "concept_ref": CONCEPT_REF_WEIGHT}
    )
    pool_size = max(top_k, s.rerank_candidates) if s.rerank_model else top_k
    pool = fused[:pool_size]
    loaded = await _load(session, [cid for cid, _, _ in pool])
    chunks = []
    for cid, score, ranks in pool:
        c = loaded[cid]
        c.score, c.ranks = score, ranks
        chunks.append(c)

    if s.rerank_model and chunks:
        try:
            chunks = await _rerank(q.text, chunks, top_k)
        except Exception:  # reranker is an optimisation; never fail the request because of it
            log.exception("rerank failed; falling back to RRF order")
            chunks = chunks[:top_k]

    update_current_span(
        input={
            "question": question,
            "refs": [str(r) for r in q.refs],
            "acts": q.acts,
            "concept_refs": [f"{r.act}:{r}" for r in q.concept_refs],
        },
        output=[{"ref": c.ref_label, "score": round(c.score, 4), "ranks": c.ranks} for c in chunks],
        metadata={"candidates": {k: len(v) for k, v in rankings.items()}},
    )
    return chunks
