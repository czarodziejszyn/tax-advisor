"""Evaluation metrics: retrieval (hit@k, recall@k, MRR) and citation accuracy.

Expected references use the format "act:art[:ust[:pkt]]", e.g. "pit:22:9:3", "pit:13::8", "ryczalt:12:1".
A retrieved chunk matches if it is the same provision or a *containing* one: a chunk for the whole
art. 22 ust. 9 matches the expectation "pit:22:9:3", but a chunk for pkt 4 does not.
"""

from collections.abc import Sequence
from dataclasses import dataclass


def parse_ref(ref: str) -> tuple[str, str, str | None, str | None]:
    parts = ref.split(":")
    act, art = parts[0], parts[1]
    ust = parts[2] if len(parts) > 2 and parts[2] else None
    pkt = parts[3] if len(parts) > 3 and parts[3] else None
    return act, art, ust, pkt


def ref_matches(expected: str, document_key: str, ref_path: dict) -> bool:
    act, art, ust, pkt = parse_ref(expected)
    if document_key != act or ref_path.get("art") != art:
        return False
    for level, want in (("ust", ust), ("pkt", pkt)):
        got = ref_path.get(level)
        if want is None:
            continue  # expectation is broader than the chunk: any sub-unit matches
        if got is not None and got != want:
            return False
    return True


@dataclass
class RetrievalScores:
    first_relevant_rank: int | None  # 1-based, None if not retrieved
    recall: float  # fraction of expected refs covered by the top-k
    hits: dict[int, bool]  # k -> any relevant in top-k


def score_retrieval(
    expected: Sequence[str], retrieved: Sequence[tuple[str, dict]], ks: Sequence[int] = (1, 3, 5, 8)
) -> RetrievalScores:
    """`retrieved` = [(document_key, ref_path), ...] in rank order."""
    first = None
    covered = set()
    for rank, (doc_key, path) in enumerate(retrieved, start=1):
        matched = [e for e in expected if ref_matches(e, doc_key, path)]
        if matched and first is None:
            first = rank
        covered.update(matched)
    return RetrievalScores(
        first_relevant_rank=first,
        recall=len(covered) / len(expected) if expected else 1.0,
        hits={k: first is not None and first <= k for k in ks},
    )


def citation_precision(expected: Sequence[str], cited: Sequence[tuple[str, dict]]) -> float | None:
    """Share of cited sources that are among the expected provisions (None if nothing cited).
    A strict lower bound: citing a correct provision that the dataset doesn't list counts as a miss."""
    if not cited:
        return None
    good = sum(any(ref_matches(e, k, p) for e in expected) for k, p in cited)
    return good / len(cited)


def _num_eq(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) < 1e-9
    except (TypeError, ValueError):
        return str(a) == str(b)


def score_tool_use(
    expected_tool: str | None, expected_args: dict, expected_numbers: list[str], calls: list, answer: str
) -> dict:
    """Tool-use metrics for one calculation item.
    `calls` = [(name, arguments_dict), ...]. With `expected_tool=None` the right behaviour is to ask a
    clarifying question instead of calling a tool."""
    from app.guardrails.numbers import AMOUNT_RE, BARE_RE, _extract

    names = [n for n, _ in calls]
    if expected_tool is None:
        return {"tool_correct": not calls, "args_correct": None, "numbers_recall": None}
    from app.tools.registry import TOOLS

    def effective(args: dict) -> dict:  # apply the tool's defaults, so omitting a default arg is fine
        try:
            return TOOLS[expected_tool].input_model.model_validate(args).model_dump(mode="json")
        except Exception:
            return args

    matching = [effective(a) for n, a in calls if n == expected_tool]
    args_ok = any(all(k in a and _num_eq(a[k], v) for k, v in expected_args.items()) for a in matching)
    found = {v for _, v in _extract(AMOUNT_RE, answer)} | {v for _, v in _extract(BARE_RE, answer)}
    hits = sum(any(abs(float(f) - float(e)) < 1 for f in found) for e in expected_numbers)
    return {
        "tool_correct": expected_tool in names,
        "args_correct": args_ok,
        "numbers_recall": hits / len(expected_numbers) if expected_numbers else None,
    }
