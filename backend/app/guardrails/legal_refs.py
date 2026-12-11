"""Legal reference verification.

Every provision the answer names ("art. 30c ust. 2 pkt 1 ustawy o PIT") must be backed by a retrieved source,
a calculator's legal source, or the user's own question. A reference is backed when it is compatible with
one of those: same article, and ust./pkt. equal where both sides specify them (a mention of a whole article
is backed by a source for one of its punkty, and vice versa). When both sides name an act, the acts must match.
"""

from dataclasses import dataclass, field

from app.retrieval.query import LegalRef, extract_refs


@dataclass
class RefCheck:
    passed: bool
    checked: int
    unverified: list[str] = field(default_factory=list)


def compatible(a: LegalRef, b: LegalRef) -> bool:
    if a.art != b.art:
        return False
    if a.act and b.act and a.act != b.act:
        return False
    for level in ("ust", "pkt"):
        x, y = getattr(a, level), getattr(b, level)
        if x and y and x != y:
            return False
    return True


def source_ref(document_key: str, ref_path: dict) -> LegalRef:
    return LegalRef(
        art=ref_path.get("art", ""),
        ust=ref_path.get("ust"),
        pkt=ref_path.get("pkt"),
        act=document_key or None,
    )


def check_legal_refs(answer: str, *, sources: list[LegalRef], texts: list[str]) -> RefCheck:
    """`sources`: refs of retrieved chunks; `texts`: other allowed text (question, calculator sources)."""
    allowed = list(sources)
    for t in texts:
        allowed += extract_refs(t)
    mentioned = extract_refs(answer)
    unverified = [
        str(r) + (f" ({r.act})" if r.act else "")
        for r in mentioned
        if not any(compatible(r, s) for s in allowed)
    ]
    return RefCheck(passed=not unverified, checked=len(mentioned), unverified=list(dict.fromkeys(unverified)))
