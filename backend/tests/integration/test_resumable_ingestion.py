"""Ingestion interrupted by an embedding quota resumes from the persisted cache."""

import litellm
import pytest
from sqlalchemy import delete, func, select, text

from app.db.models import Chunk, Document, EmbeddingCache
from app.db.session import get_engine, get_sessionmaker
from app.ingestion import run
from app.ingestion.chunker import chunk_articles
from app.ingestion.sources import ActSource
from app.ingestion.structure import Article, Ust
from app.llm import embeddings

pytestmark = pytest.mark.integration
SOURCE = ActSource(
    key="test_resume",
    eli="DU/2026/1",
    title="Ustawa testowa",
    short_name="ustawa testowa",
    citation_suffix="ustawy testowej",
)


async def _db_available() -> bool:
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1 FROM embedding_cache LIMIT 1"))
        return True
    except Exception:
        return False


async def _cleanup(hashes):
    async with get_sessionmaker()() as s:
        await s.execute(delete(Document).where(Document.key == SOURCE.key))
        await s.execute(delete(EmbeddingCache).where(EmbeddingCache.text_hash.in_(hashes)))
        await s.commit()


async def test_resume_after_quota(monkeypatch):
    if not await _db_available():
        pytest.skip("database (with migration 0002) not available")
    arts = [Article(str(i), None, [Ust("1", f"Przepis numer {i} o podatku.")]) for i in range(1, 8)]
    drafts = chunk_articles(arts, citation_suffix=SOURCE.citation_suffix, act_name="Ustawa testowa")
    hashes = [d.text_hash for d in drafts]
    await _cleanup(hashes)
    monkeypatch.setattr(run.get_settings(), "embedding_batch_size", 3)

    real = embeddings.embed_texts
    calls = []

    async def quota_after_first_batch(texts, kind="document"):
        calls.append(len(texts))
        if len(calls) > 1:
            raise litellm.RateLimitError("Embed content requests per day limit exceeded", "gemini", "m")
        return await real(texts, kind)

    monkeypatch.setattr(run, "embed_texts", quota_after_first_batch)
    with pytest.raises(run.EmbeddingQuotaExhausted, match="3/7"):
        await run.upsert_document(SOURCE, None, drafts)

    async with get_sessionmaker()() as s:
        assert (
            await s.scalar(
                select(func.count()).select_from(EmbeddingCache).where(EmbeddingCache.text_hash.in_(hashes))
            )
            == 3
        )

    calls.clear()
    monkeypatch.setattr(
        run, "embed_texts", lambda texts, kind="document": (calls.append(len(texts)), real(texts, kind))[1]
    )
    await run.upsert_document(SOURCE, None, drafts)
    assert sum(calls) == 4  # only the chunks that were not cached
    async with get_sessionmaker()() as s:
        doc_id = await s.scalar(select(Document.id).where(Document.key == SOURCE.key))
        assert await s.scalar(select(func.count()).select_from(Chunk).where(Chunk.document_id == doc_id)) == 7
    await _cleanup(hashes)
    await get_engine().dispose()
