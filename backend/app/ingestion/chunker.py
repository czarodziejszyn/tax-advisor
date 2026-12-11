"""Turn parsed articles into retrievable, citable chunks.

Granularity:
- one chunk per ustęp (or per article without ustępy), so citations are precise;
- a long ustęp is split into one chunk per punkt, each prefixed with the ustęp's intro so it reads
  standalone (e.g. art. 21 ust. 1 has ~290 punkty: "Wolne od podatku dochodowego są: ... pkt 148 ...");
- repealed units ("(uchylony)") are skipped.
"""

import hashlib
from dataclasses import dataclass

from app.ingestion.structure import Article, Pkt, Ust, is_repealed
from app.retrieval.text import approx_tokens

MAX_UST_TOKENS = 450
MAX_CHUNK_TOKENS = 1500  # hard cap: embedding models typically accept ~2k tokens


@dataclass
class ChunkDraft:
    ordinal: int
    article: str
    ref_path: dict
    ref_label: str
    chapter: str | None
    text: str  # legal text shown to users and to the LLM
    embed_text: str  # text + context header, used for embeddings and full-text search

    @property
    def text_hash(self) -> str:
        return hashlib.sha256(self.embed_text.encode()).hexdigest()

    @property
    def token_count(self) -> int:
        return approx_tokens(self.text)


def format_ref(art: str, ust: str | None = None, pkt: str | None = None, marker: str = "ust.") -> str:
    ref = f"art. {art}"
    if ust:
        ref += f" {marker} {ust}"
    if pkt:
        ref += f" pkt {pkt}"
    return ref


def _ust_text(art: Article, ust: Ust, pkts: list[Pkt] | None = None) -> str:
    if not ust.num:
        head = f"Art. {art.num}."
    elif ust.marker == "§":
        head = f"Art. {art.num}. § {ust.num}."
    else:
        head = f"Art. {art.num}. {ust.num}."
    lines = [f"{head} {ust.intro}".strip()]
    lines += [f"{p.num}) {p.text}" for p in (ust.pkts if pkts is None else pkts) if not is_repealed(p.text)]
    return "\n".join(lines)


def _split_hard(text: str, max_tokens: int) -> list[str]:
    """Last-resort split of a very long unit: on line/semicolon boundaries, then commas, then a hard cut,
    so every piece fits the embedding model."""
    max_chars = max_tokens * 3

    def pack(pieces: list[str], sep: str) -> list[str]:
        out, buf = [], ""
        for piece in pieces:
            if buf and len(buf) + len(sep) + len(piece) > max_chars:
                out.append(buf)
                buf = ""
            buf = f"{buf}{sep}{piece}" if buf else piece
        if buf:
            out.append(buf)
        return out

    parts = pack(text.replace("; ", ";\n").split("\n"), "\n")
    result = []
    for part in parts:
        if len(part) <= max_chars:
            result.append(part)
            continue
        for sub in pack(part.split(", "), ", "):
            result.extend(sub[i : i + max_chars] for i in range(0, len(sub), max_chars))
    return result


def chunk_articles(articles: list[Article], *, citation_suffix: str, act_name: str) -> list[ChunkDraft]:
    """`citation_suffix` is the act name in genitive used in labels ("ustawy o PIT")."""
    drafts: list[ChunkDraft] = []
    seen: dict[str, int] = {}

    def add(art: Article, ust: Ust, pkt: str | None, text: str) -> None:
        ref = format_ref(art.num, ust.num, pkt, ust.marker)
        # Amendments occasionally leave two units with the same number (e.g. two "pkt 5" in one ustęp).
        seen[ref] = seen.get(ref, 0) + 1
        if seen[ref] > 1:
            ref = f"{ref} (wyst. {seen[ref]})"
        header = f"{act_name} — {ref}" + (f" — {art.chapter}" if art.chapter else "")
        pieces = _split_hard(text, MAX_CHUNK_TOKENS) if approx_tokens(text) > MAX_CHUNK_TOKENS else [text]
        for part_no, piece in enumerate(pieces, start=1):
            part = f" (cz. {part_no}/{len(pieces)})" if len(pieces) > 1 else ""
            drafts.append(
                ChunkDraft(
                    ordinal=len(drafts),
                    article=art.num,
                    ref_path={k: v for k, v in {"art": art.num, "ust": ust.num, "pkt": pkt}.items() if v},
                    ref_label=f"{ref} {citation_suffix}{part}",
                    chapter=art.chapter,
                    text=piece,
                    embed_text=f"{header}\n{piece}",
                )
            )

    for art in articles:
        for ust in art.ust:
            if is_repealed(ust.intro) and not ust.pkts:
                continue
            full = _ust_text(art, ust)
            live_pkts = [p for p in ust.pkts if not is_repealed(p.text)]
            if approx_tokens(full) <= MAX_UST_TOKENS or len(live_pkts) <= 1:
                add(art, ust, None, full)
                continue
            for p in live_pkts:
                add(art, ust, p.num, _ust_text(art, ust, [p]))
    return drafts
