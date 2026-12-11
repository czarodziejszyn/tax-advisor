"""Hybrid retrieval against a real Postgres+pgvector (docker compose up -d db; alembic upgrade head).
Uses a dedicated document key so it doesn't interfere with ingested data, and cleans up after itself."""

import pytest
from sqlalchemy import delete, func, text

from app.db.models import Chunk, Document
from app.db.session import get_engine, get_sessionmaker
from app.ingestion.chunker import chunk_articles
from app.ingestion.structure import Article, Pkt, Ust
from app.llm.embeddings import embed_texts
from app.retrieval.search import retrieve
from app.retrieval.text import stemmed_text

pytestmark = pytest.mark.integration
KEY = "test_act"


async def _db_available() -> bool:
    try:
        async with get_engine().connect() as conn:
            await conn.execute(text("SELECT 1 FROM chunks LIMIT 1"))
        return True
    except Exception:
        return False


@pytest.fixture
async def seeded():
    if not await _db_available():
        pytest.skip("database not available")
    arts = [
        Article(
            "30c",
            "Rozdział 6",
            [
                Ust(
                    "1",
                    "Podatek od dochodów z pozarolniczej działalności gospodarczej "
                    "wynosi 19 % podstawy obliczenia podatku.",
                )
            ],
        ),
        Article(
            "21",
            "Rozdział 3",
            [
                Ust(
                    "1",
                    "Wolne od podatku dochodowego są:",
                    [
                        Pkt(
                            "148",
                            "przychody z umów zlecenia uzyskane przez podatnika do dnia ukończenia 26. roku życia "
                            * 12,
                        ),
                        Pkt("149", "przychody z tytułu zwrotu kosztów podróży służbowej " * 12),
                    ],
                )
            ],
        ),
        Article(
            "45",
            "Rozdział 7",
            [
                Ust(
                    "1",
                    "Podatnicy są obowiązani składać zeznanie w terminie do dnia 30 "
                    "kwietnia roku następującego po roku podatkowym.",
                )
            ],
        ),
    ]
    drafts = chunk_articles(arts, citation_suffix="ustawy testowej", act_name="Ustawa testowa")
    vecs = await embed_texts([d.embed_text for d in drafts])
    async with get_sessionmaker()() as s:
        await s.execute(delete(Document).where(Document.key == KEY))
        s.add(
            Document(
                source_type="act",
                key=KEY,
                title="Ustawa testowa",
                short_name="ustawa testowa",
                content_hash="x",
                chunks=[
                    Chunk(
                        ordinal=d.ordinal,
                        article=d.article,
                        ref_path=d.ref_path,
                        ref_label=d.ref_label,
                        chapter=d.chapter,
                        text=d.text,
                        text_hash=d.text_hash,
                        search_tsv=func.to_tsvector("simple", stemmed_text(d.embed_text)),
                        embedding=v,
                        embedding_model="fake",
                        token_count=d.token_count,
                    )
                    for d, v in zip(drafts, vecs, strict=True)
                ],
            )
        )
        await s.commit()
    yield
    async with get_sessionmaker()() as s:
        await s.execute(delete(Document).where(Document.key == KEY))
        await s.commit()
    await get_engine().dispose()


async def _labels(question):
    async with get_sessionmaker()() as s:
        return [c.ref_label for c in await retrieve(s, question, top_k=5, acts=[KEY])]


async def test_lexical_and_vector_find_relevant_unit(seeded):
    labels = await _labels("Do kiedy trzeba złożyć zeznanie roczne?")
    assert labels[0] == "art. 45 ust. 1 ustawy testowej"


async def test_exact_reference_lookup(seeded):
    labels = await _labels("Co stanowi art. 21 ust. 1 pkt 149?")
    assert labels[0] == "art. 21 ust. 1 pkt 149 ustawy testowej"
