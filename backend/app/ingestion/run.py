"""Ingestion CLI: download → parse → chunk → embed → upsert.

    uv run python -m app.ingestion.run                 # all acts
    uv run python -m app.ingestion.run --act pit       # one act
    uv run python -m app.ingestion.run --refresh       # re-download PDFs
    uv run python -m app.ingestion.run --dry-run       # parse + chunk only, print stats

Idempotent: unchanged documents are skipped, and embeddings are reused by content hash, so a re-run after
a small amendment only embeds the changed chunks (important on free-tier rate limits).
"""

import argparse
import asyncio
import hashlib
import logging
from collections import Counter

import litellm
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.config import get_settings
from app.db.models import Chunk, Document, EmbeddingCache
from app.db.session import get_sessionmaker
from app.ingestion.chunker import ChunkDraft, chunk_articles
from app.ingestion.pdf import extract_consolidated_date, extract_lines
from app.ingestion.sources import ACTS, ActSource, download_act_pdf
from app.ingestion.structure import parse_articles
from app.llm.embeddings import embed_texts
from app.observability.tracing import flush, get_langfuse
from app.retrieval.text import stemmed_text

log = logging.getLogger("ingestion")


def build_chunks(source: ActSource, *, refresh: bool = False):
    pdf = download_act_pdf(source, get_settings().data_dir / "raw", refresh=refresh)
    as_of = extract_consolidated_date(pdf)
    articles = parse_articles(extract_lines(pdf))
    drafts = chunk_articles(
        articles, citation_suffix=source.citation_suffix, act_name=source.short_name.capitalize()
    )
    return as_of, articles, drafts


class EmbeddingQuotaExhausted(RuntimeError):
    pass


async def _load_cache(model: str, hashes: list[str]) -> dict:
    if not hashes:
        return {}
    async with get_sessionmaker()() as session:
        rows = await session.execute(
            select(EmbeddingCache.text_hash, EmbeddingCache.embedding).where(
                EmbeddingCache.model == model, EmbeddingCache.text_hash.in_(hashes)
            )
        )
        return dict(rows.all())


async def _embed_and_cache(key: str, todo: list[ChunkDraft]) -> dict:
    """Embed in batches and persist each batch immediately (own transaction), so progress survives quota
    errors. Raises EmbeddingQuotaExhausted with a resumable message when the provider keeps refusing."""
    s = get_settings()
    out: dict = {}
    step = s.embedding_batch_size
    for i in range(0, len(todo), step):
        batch = todo[i : i + step]
        try:
            vectors = await embed_texts([d.embed_text for d in batch])
        except litellm.RateLimitError as e:
            raise EmbeddingQuotaExhausted(
                f"{key}: embedding quota exhausted after {i}/{len(todo)} new chunks; progress is saved, "
                "re-run the same command later to continue."
            ) from e
        rows = [
            {"model": s.embedding_model, "text_hash": d.text_hash, "embedding": list(map(float, v))}
            for d, v in zip(batch, vectors, strict=True)
        ]
        async with get_sessionmaker()() as cache_session:
            await cache_session.execute(insert(EmbeddingCache).values(rows).on_conflict_do_nothing())
            await cache_session.commit()
        out.update({d.text_hash: v for d, v in zip(batch, vectors, strict=True)})
    return out


async def upsert_document(source: ActSource, as_of, drafts: list[ChunkDraft]) -> None:
    s = get_settings()
    content_hash = hashlib.sha256("\n".join(d.embed_text for d in drafts).encode()).hexdigest()

    async with get_sessionmaker()() as session:
        doc = await session.scalar(
            select(Document).where(Document.key == source.key, Document.valid_from == as_of)
        )
        if doc is not None and doc.content_hash == content_hash:
            missing = await session.scalar(
                select(func.count())
                .select_from(Chunk)
                .where(
                    Chunk.document_id == doc.id,
                    (Chunk.embedding.is_(None)) | (Chunk.embedding_model != s.embedding_model),
                )
            )
            if not missing:
                log.info("%s: unchanged (as of %s), skipping", source.key, as_of)
                return

        # Reuse embeddings computed earlier for identical text with the same model (any version of the act).
        cached = dict(
            (
                await session.execute(
                    select(Chunk.text_hash, Chunk.embedding)
                    .join(Document)
                    .where(
                        Document.key == source.key,
                        Chunk.embedding_model == s.embedding_model,
                        Chunk.embedding.is_not(None),
                    )
                )
            ).all()
        )
        cached.update(
            await _load_cache(s.embedding_model, [d.text_hash for d in drafts if d.text_hash not in cached])
        )
        todo = [d for d in drafts if d.text_hash not in cached]
        log.info(
            "%s: %d chunks, %d cached embeddings, %d to embed",
            source.key,
            len(drafts),
            len(drafts) - len(todo),
            len(todo),
        )
        if todo:
            cached.update(await _embed_and_cache(source.key, todo))

        if doc is None:
            doc = Document(source_type="act", key=source.key, valid_from=as_of)
            session.add(doc)
        doc.title = source.title
        doc.short_name = source.short_name
        doc.eli = source.eli
        doc.url = source.isap_url
        doc.consolidated_as_of = as_of
        doc.content_hash = content_hash
        doc.chunks = [
            Chunk(
                ordinal=d.ordinal,
                article=d.article,
                ref_path=d.ref_path,
                ref_label=d.ref_label,
                chapter=d.chapter,
                text=d.text,
                text_hash=d.text_hash,
                search_tsv=func.to_tsvector("simple", stemmed_text(d.embed_text)),
                embedding=cached[d.text_hash],
                embedding_model=s.embedding_model,
                token_count=d.token_count,
                valid_from=as_of,
            )
            for d in drafts
        ]
        await session.flush()

        # A newer consolidated text supersedes older versions of the same act (needs a date to compare).
        if as_of is not None:
            await session.execute(
                update(Document)
                .where(Document.key == source.key, Document.valid_from < as_of, Document.valid_to.is_(None))
                .values(valid_to=as_of)
            )
            await session.execute(
                update(Chunk)
                .where(
                    Chunk.document_id.in_(
                        select(Document.id).where(Document.key == source.key, Document.valid_to == as_of)
                    ),
                    Chunk.valid_to.is_(None),
                )
                .values(valid_to=as_of)
            )
        await session.commit()
        log.info("%s: stored %d chunks (as of %s)", source.key, len(drafts), as_of)


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--act", choices=sorted(ACTS), action="append", help="act key (repeatable)")
    parser.add_argument("--refresh", action="store_true", help="re-download PDFs")
    parser.add_argument("--dry-run", action="store_true", help="parse and chunk only")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("LiteLLM").setLevel(logging.WARNING)
    get_langfuse()

    for key in args.act or sorted(ACTS):
        source = ACTS[key]
        as_of, articles, drafts = build_chunks(source, refresh=args.refresh)
        if args.dry_run:
            toks = sorted(d.token_count for d in drafts)
            dupes = [k for k, v in Counter(d.ref_label for d in drafts).items() if v > 1]
            print(
                f"{key}: as of {as_of}, {len(articles)} articles, {len(drafts)} chunks, "
                f"~{sum(toks)} tokens (median {toks[len(toks) // 2]}, max {toks[-1]}), "
                f"duplicate labels: {len(dupes)}"
            )
            continue
        try:
            await upsert_document(source, as_of, drafts)
        except EmbeddingQuotaExhausted as e:
            log.error("%s", e)
            raise SystemExit(2) from e
    flush()


if __name__ == "__main__":
    asyncio.run(main())
