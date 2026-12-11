"""Embeddings, selected by EMBEDDING_MODEL:

- any LiteLLM model string ("gemini/gemini-embedding-001", "ollama/bge-m3", ...): hosted/served models;
- "local/<huggingface-id>" (e.g. "local/intfloat/multilingual-e5-small"): in-process sentence-transformers,
  free and deterministic; needs the optional extra: `uv sync --extra local`;
- "fake": hashed bag-of-stems, no network or key; for unit tests only (it is essentially lexical).
"""

import asyncio
import hashlib
import logging
import math
import re
from functools import lru_cache
from typing import Literal

import litellm

from app.config import get_settings
from app.observability.tracing import observe
from app.retrieval.text import stem_tokens

log = logging.getLogger(__name__)

MAX_RETRIES = 6


def _fake_embedding(text: str, dim: int) -> list[float]:
    vec = [0.0] * dim
    for tok in stem_tokens(text):
        h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "big")
        vec[h % dim] += 1.0 if (h >> 32) & 1 else -1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


async def _embed_batch(batch: list[str]) -> list[list[float]]:
    s = get_settings()
    delay = 5.0
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = await litellm.aembedding(model=s.embedding_model, input=batch, dimensions=s.embedding_dim)
            return [item["embedding"] for item in resp.data]
        except (litellm.RateLimitError, litellm.ServiceUnavailableError, litellm.Timeout) as e:
            # A daily quota won't recover within minutes of backoff: fail fast (ingestion resumes later).
            if attempt == MAX_RETRIES or re.search(r"per ?day", str(e), re.IGNORECASE):
                raise
            log.warning(
                "embedding rate-limited/unavailable (%s); retry %d in %.0fs", type(e).__name__, attempt, delay
            )
            await asyncio.sleep(delay)
            delay = min(delay * 2, 90)
    raise AssertionError("unreachable")


@lru_cache(maxsize=1)
def _local_model(name: str):
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(name, device="cpu")


def _local_embed(texts: list[str], kind: str) -> list[list[float]]:
    name = get_settings().embedding_model.removeprefix("local/")
    if "e5" in name.lower():  # E5 models are trained with these prefixes
        texts = [f"{'query' if kind == 'query' else 'passage'}: {t}" for t in texts]
    vecs = _local_model(name).encode(texts, batch_size=32, normalize_embeddings=True, show_progress_bar=False)
    return [v.tolist() for v in vecs]


async def embed_texts(texts: list[str], kind: Literal["document", "query"] = "document") -> list[list[float]]:
    s = get_settings()
    if s.embedding_model == "fake":
        return [_fake_embedding(t, s.embedding_dim) for t in texts]
    if s.embedding_model.startswith("local/"):
        out = await asyncio.to_thread(_local_embed, texts, kind)
        if out and len(out[0]) != s.embedding_dim:
            raise ValueError(f"embedding dim {len(out[0])} != EMBEDDING_DIM {s.embedding_dim}")
        return out
    out: list[list[float]] = []
    for i in range(0, len(texts), s.embedding_batch_size):
        batch = texts[i : i + s.embedding_batch_size]
        out.extend(await _embed_batch(batch))
        if len(texts) > s.embedding_batch_size:
            log.info("embedded %d/%d", min(i + s.embedding_batch_size, len(texts)), len(texts))
    for v in out:
        if len(v) != s.embedding_dim:
            raise ValueError(f"embedding dim {len(v)} != EMBEDDING_DIM {s.embedding_dim}")
    return out


@observe(name="embed-query", as_type="embedding")
async def embed_query(text: str) -> list[float]:
    return (await embed_texts([text], kind="query"))[0]
