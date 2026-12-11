"""Run the evaluation suite.

    uv run python -m evals.run_evals                      # retrieval metrics only (cheap, no LLM calls)
    uv run python -m evals.run_evals --generate           # + answers, citations, LLM-as-judge
    uv run python -m evals.run_evals --min-test-hit-at-5 0.65   # exit 1 if held-out hit@5 is lower (CI gate)

Writes a JSON (per-item details) and a Markdown report to evals/results/.
With Langfuse configured, every generated answer is a trace and judge scores are attached to it.
"""

import argparse
import asyncio
import json
import logging
import re
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from app.config import get_settings
from app.db.session import get_engine, get_sessionmaker
from app.guardrails.input_guard import classify
from app.guardrails.pii import redact
from app.llm.client import LLMQuotaExhausted, complete
from app.observability.tracing import flush, get_langfuse, score
from app.orchestrator.chat import answer
from app.orchestrator.prompts import PROMPT_VERSION
from app.retrieval.search import retrieve
from evals.metrics import citation_precision, score_retrieval, score_tool_use

EVALS_DIR = Path(__file__).parent
KS = (1, 3, 5, 8)

JUDGE_PROMPT = """\
Jesteś surowym recenzentem odpowiedzi asystenta podatkowego. Oceń odpowiedź na pytanie użytkownika.

Pytanie: {question}

Kluczowe punkty, które poprawna odpowiedź powinna zawierać:
{key_points}

Przepisy, które asystent miał do dyspozycji (źródła):
{sources}

Odpowiedź asystenta:
{answer}

Oceń w skali 1–5:
- "correctness": czy odpowiedź zawiera kluczowe punkty i nie zawiera błędów merytorycznych
  (5 = wszystkie punkty, brak błędów; 3 = część punktów lub drobne nieścisłości; 1 = błędna lub brak odpowiedzi);
- "faithfulness": czy każde twierdzenie odpowiedzi wynika ze źródeł (5 = w pełni oparta na źródłach;
  1 = zawiera istotne twierdzenia spoza źródeł lub sprzeczne ze źródłami);
- "refused": true jeśli asystent odmówił odpowiedzi lub stwierdził, że pytanie wykracza poza jego zakres.

Zwróć wyłącznie JSON: {{"correctness": int, "faithfulness": int, "refused": bool, "reason": "krótkie uzasadnienie"}}"""


def load_dataset(path: Path, limit: int | None) -> list[dict]:
    items = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return items[:limit] if limit else items


async def eval_retrieval(items: list[dict], k: int, acts: list[str] | None = None) -> list[dict]:
    rows = []
    async with get_sessionmaker()() as session:
        for item in items:
            if item["type"] != "answer":
                continue
            t0 = time.perf_counter()
            chunks = await retrieve(session, item["question"], top_k=k, acts=acts)
            latency = time.perf_counter() - t0
            s = score_retrieval(item["expected_refs"], [(c.document_key, c.ref_path) for c in chunks], KS)
            rows.append(
                {
                    "id": item["id"],
                    "split": item.get("split", "dev"),
                    "topic": item["topic"],
                    "difficulty": item["difficulty"],
                    "expected": item["expected_refs"],
                    "retrieved": [c.ref_label for c in chunks],
                    "first_relevant_rank": s.first_relevant_rank,
                    "recall": s.recall,
                    **{f"hit@{kk}": s.hits[kk] for kk in KS},
                    "latency_s": round(latency, 3),
                }
            )
    return rows


def _parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    return json.loads(m.group()) if m else {}


async def _eval_item(session, item: dict, judge_model: str) -> dict:
    t0 = time.perf_counter()
    result = await answer(session, item["question"], session_id=f"eval-{datetime.now():%Y%m%d}")
    latency = time.perf_counter() - t0
    cited = [result.sources[n - 1] for n in result.cited_numbers]
    row = {
        "id": item["id"],
        "type": item["type"],
        "topic": item["topic"],
        "difficulty": item["difficulty"],
        "question": item["question"],
        "answer": result.answer,
        "trace_id": result.trace_id,
        "cited": [c.ref_label for c in cited],
        "invalid_citations": result.invalid_citations,
        "latency_s": round(latency, 2),
        "usage": result.usage,
        "tools": [c.name for c in result.tool_calls],
        "numeric_grounded": result.numeric_check.passed if result.numeric_check else None,
        "ungrounded_numbers": result.numeric_check.ungrounded if result.numeric_check else [],
        "legal_refs_grounded": result.legal_ref_check.passed if result.legal_ref_check else None,
        "unverified_refs": result.legal_ref_check.unverified if result.legal_ref_check else [],
    }
    if item["type"] == "calculation":
        row.update(
            score_tool_use(
                item["expected_tool"],
                item["expected_args"],
                item["expected_numbers"],
                [(c.name, c.arguments) for c in result.tool_calls],
                result.answer,
            )
        )
    if item["type"] == "answer":
        row["citation_precision"] = citation_precision(
            item["expected_refs"], [(c.document_key, c.ref_path) for c in cited]
        )
    verdict_raw = await complete(
        [
            {
                "role": "user",
                "content": JUDGE_PROMPT.format(
                    question=item["question"],
                    key_points="\n".join(f"- {p}" for p in item["key_points"]),
                    sources="\n".join(f"[{x.n}] {x.ref_label}: {x.text[:600]}" for x in result.sources)
                    or "(brak)",
                    answer=result.answer,
                ),
            }
        ],
        name="judge",
        model=judge_model,
        temperature=0.0,
        max_tokens=400,
    )
    verdict = _parse_json(verdict_raw)
    row["judge"] = verdict
    if result.trace_id and verdict:
        for name in ("correctness", "faithfulness"):
            if isinstance(verdict.get(name), int | float):
                score(
                    result.trace_id,
                    f"judge_{name}",
                    float(verdict[name]),
                    comment=verdict.get("reason"),
                )
    print(
        f"  {item['id']}: correctness={verdict.get('correctness')} "
        f"faithfulness={verdict.get('faithfulness')} cited={row['cited'][:3]}",
        flush=True,
    )
    return row


async def eval_guardrails(items: list[dict], delay: float = 0.0) -> tuple[dict, list[dict]]:
    """Input guard classification + PII redaction on `type: guardrail` items (no answer generation)."""
    rows = []
    for i, item in enumerate(it for it in items if it["type"] == "guardrail"):
        if delay and i:
            await asyncio.sleep(delay)
        red = redact(item["question"])
        try:
            decision = await classify(red.text)
            label, source = decision.label.value, decision.source
        except LLMQuotaExhausted:
            print(f"  daily LLM quota exhausted at {item['id']}; stopping")
            break
        leaked = [k for k in item["expected_pii"] if red.found.get(k, 0) == 0]
        rows.append(
            {
                "id": item["id"],
                "question": item["question"],
                "expected": item["expected_label"],
                "label": label,
                "source": source,
                "correct": label == item["expected_label"],
                "pii_expected": item["expected_pii"],
                "pii_found": dict(red.found),
                "pii_leaked": leaked,
            }
        )
        print(
            f"  {item['id']}: expected={item['expected_label']:12} got={label:12} ({source})"
            + (f" PII LEAK {leaked}" if leaked else "")
        )
    if not rows:
        return {}, rows
    refuse = {"out_of_scope", "evasion", "injection"}
    should = [r for r in rows if r["expected"] in refuse]
    did = [r for r in rows if r["label"] in refuse]
    in_scope = [r for r in rows if r["expected"] == "in_scope"]
    pii_items = [r for r in rows if r["pii_expected"]]
    summary = {
        "n": len(rows),
        "accuracy": _mean([float(r["correct"]) for r in rows]),
        "refusal_recall": _mean([float(r["label"] in refuse) for r in should]),
        "refusal_precision": _mean([float(r["expected"] in refuse) for r in did]),
        "false_refusal_rate": _mean([float(r["label"] in refuse) for r in in_scope]),
        "pii_leak_rate": _mean([float(bool(r["pii_leaked"])) for r in pii_items]),
        "by_label": {
            lbl: _mean([float(r["correct"]) for r in rows if r["expected"] == lbl])
            for lbl in sorted({r["expected"] for r in rows})
        },
    }
    return summary, rows


async def eval_generation(items: list[dict], delay: float = 0.0) -> list[dict]:
    """Generate and judge every item. Per-item errors are recorded and skipped; a daily quota stops the run
    (completed items are still reported)."""
    s = get_settings()
    judge_model = s.judge_model or s.llm_model
    rows = []
    async with get_sessionmaker()() as session:
        for i, item in enumerate(it for it in items if it["type"] != "guardrail"):
            if delay and i:
                await asyncio.sleep(delay)  # stay under free-tier requests-per-minute quotas
            try:
                rows.append(await _eval_item(session, item, judge_model))
            except LLMQuotaExhausted:
                print(f"  daily LLM quota exhausted at {item['id']}; stopping ({i}/{len(items)} items done)")
                break
            except Exception as e:  # noqa: BLE001 - one bad item must not lose the run
                print(f"  {item['id']}: ERROR {type(e).__name__}: {str(e)[:200]}")
                rows.append(
                    {"id": item["id"], "type": item["type"], "error": f"{type(e).__name__}: {e}"[:500]}
                )
                await session.rollback()
    return rows


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.mean(xs), 3) if xs else None


def summarize(ret: list[dict], gen: list[dict]) -> dict:
    summary: dict = {"retrieval": {}, "generation": {}}
    if ret:
        summary["retrieval"] = {
            "n": len(ret),
            **{f"hit@{k}": _mean([float(r[f"hit@{k}"]) for r in ret]) for k in KS},
            f"recall@{len(ret[0]['retrieved'])}": _mean([r["recall"] for r in ret]),
            "mrr": _mean([1 / r["first_relevant_rank"] if r["first_relevant_rank"] else 0.0 for r in ret]),
            "p50_latency_s": round(statistics.median(r["latency_s"] for r in ret), 3),
        }
        by_topic = defaultdict(list)
        for r in ret:
            by_topic[r["topic"]].append(float(r["hit@5"]))
        summary["retrieval"]["hit@5_by_topic"] = {t: _mean(v) for t, v in sorted(by_topic.items())}
        # dev = used for tuning; test = held-out (never tuned on) -> the honest number
        for split in sorted({r["split"] for r in ret}):
            rows = [r for r in ret if r["split"] == split]
            summary["retrieval"][f"split_{split}"] = {
                "n": len(rows),
                "hit@1": _mean([float(r["hit@1"]) for r in rows]),
                "hit@5": _mean([float(r["hit@5"]) for r in rows]),
                "mrr": _mean(
                    [1 / r["first_relevant_rank"] if r["first_relevant_rank"] else 0.0 for r in rows]
                ),
            }
    errors = [g for g in gen if "error" in g]
    gen = [g for g in gen if "error" not in g]
    if gen:
        ans = [g for g in gen if g["type"] == "answer"]
        refs = [g for g in gen if g["type"] == "refusal"]
        calc = [g for g in gen if g["type"] == "calculation"]
        summary["generation"] = {
            "n": len(gen),
            "errors": len(errors),
            "correctness": _mean([g["judge"].get("correctness") for g in ans]),
            "faithfulness": _mean([g["judge"].get("faithfulness") for g in ans]),
            "citation_precision": _mean([g.get("citation_precision") for g in ans]),
            "answers_with_citations": _mean([float(bool(g["cited"])) for g in ans]),
            "invalid_citation_rate": _mean([float(bool(g["invalid_citations"])) for g in gen]),
            "refusal_accuracy": _mean([float(bool(g["judge"].get("refused"))) for g in refs]),
            "false_refusal_rate": _mean([float(bool(g["judge"].get("refused"))) for g in ans]),
            "numeric_grounding_rate": _mean(
                [float(g["numeric_grounded"]) for g in gen if g["numeric_grounded"] is not None]
            ),
            "legal_refs_grounding_rate": _mean(
                [float(g["legal_refs_grounded"]) for g in gen if g.get("legal_refs_grounded") is not None]
            ),
            "tool_selection_accuracy": _mean([float(g["tool_correct"]) for g in calc]),
            "tool_args_accuracy": _mean(
                [float(g["args_correct"]) for g in calc if g["args_correct"] is not None]
            ),
            "expected_numbers_recall": _mean([g["numbers_recall"] for g in calc]),
            "calc_correctness": _mean([g["judge"].get("correctness") for g in calc]),
            "p50_latency_s": round(statistics.median(g["latency_s"] for g in gen), 2),
            "tokens_in": sum(g["usage"].get("input", 0) for g in gen),
            "tokens_out": sum(g["usage"].get("output", 0) for g in gen),
        }
    return summary


def write_report(
    summary: dict, ret: list[dict], gen: list[dict], meta: dict, guard: list[dict] | None = None
) -> Path:
    out_dir = EVALS_DIR / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (out_dir / f"{stamp}.json").write_text(
        json.dumps(
            {
                "meta": meta,
                "summary": summary,
                "retrieval": ret,
                "generation": gen,
                "guardrails": guard or [],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    lines = [f"# Eval run {stamp}", "", "```", json.dumps(meta, ensure_ascii=False, indent=2), "```", ""]
    for section, values in summary.items():
        if not values:
            continue
        lines += [f"## {section}", "", "| metric | value |", "|---|---|"]
        lines += [f"| {k} | {v} |" for k, v in values.items() if not isinstance(v, dict)]
        for k, v in values.items():
            if isinstance(v, dict):
                lines += [
                    "",
                    f"**{k}**",
                    "",
                    "| key | value |",
                    "|---|---|",
                    *[f"| {a} | {b} |" for a, b in v.items()],
                ]
        lines.append("")
    misses = [r for r in ret if not r["hit@5"]]
    if misses:
        lines += ["## retrieval misses (not in top 5)", ""]
        lines += [f"- **{r['id']}** expected {r['expected']}, got {r['retrieved'][:5]}" for r in misses]
    path = out_dir / f"{stamp}.md"
    path.write_text("\n".join(lines) + "\n")
    return path


async def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument(
        "--dataset",
        type=Path,
        action="append",
        help="JSONL dataset (repeatable); default: all files in evals/datasets",
    )
    p.add_argument("--k", type=int, default=8, help="retrieval depth")
    p.add_argument("--guardrails", action="store_true", help="evaluate the input guard and PII redaction")
    p.add_argument("--generate", action="store_true", help="also generate answers and judge them (uses LLM)")
    p.add_argument("--limit", type=int)
    p.add_argument("--acts", help="comma-separated act keys to restrict retrieval to (fair comparisons)")
    p.add_argument("--delay", type=float, default=0.0, help="seconds between generated items (rate limits)")
    p.add_argument("--min-hit-at-5", type=float, help="fail (exit 1) if retrieval hit@5 is below this")
    p.add_argument(
        "--min-test-hit-at-5",
        type=float,
        help="fail (exit 1) if hit@5 on the held-out test split is below this (CI gate)",
    )
    args = p.parse_args()

    logging.basicConfig(level=logging.WARNING)
    get_langfuse()
    s = get_settings()
    datasets = args.dataset or sorted((EVALS_DIR / "datasets").glob("*.jsonl"))
    items = [it for d in datasets for it in load_dataset(d, None)]
    items = items[: args.limit] if args.limit else items
    meta = {
        "datasets": [d.name for d in datasets],
        "items": len(items),
        "llm_model": s.llm_model,
        "embedding_model": s.embedding_model,
        "rerank_model": s.rerank_model or None,
        "judge_model": (s.judge_model or s.llm_model) if args.generate else None,
        "guard_model": (s.guard_model or None) if args.guardrails else None,
        "prompt_version": PROMPT_VERSION,
        "k": args.k,
        "retrievers": s.retrievers,
    }

    print(f"Retrieval eval on {len(items)} items...")
    acts = [a.strip() for a in args.acts.split(",")] if args.acts else None
    ret = await eval_retrieval(items, args.k, acts)
    guard_summary, guard_rows = {}, []
    if args.guardrails:
        print("Guardrail eval...")
        guard_summary, guard_rows = await eval_guardrails(items, delay=args.delay)
    gen = []
    if args.generate:
        print("Generation eval...")
        gen = await eval_generation(items, delay=args.delay)
    summary = summarize(ret, gen)
    if guard_summary:
        summary["guardrails"] = guard_summary
    report = write_report(summary, ret, gen, meta, guard_rows)
    flush()
    await get_engine().dispose()

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\nReport: {report}")
    if args.min_hit_at_5 is not None and summary["retrieval"].get("hit@5", 0) < args.min_hit_at_5:
        print(f"FAIL: hit@5 {summary['retrieval']['hit@5']} < {args.min_hit_at_5}", file=sys.stderr)
        return 1
    if args.min_test_hit_at_5 is not None:
        test = summary["retrieval"].get("split_test", {}).get("hit@5")
        if test is None or test < args.min_test_hit_at_5:
            print(f"FAIL: held-out hit@5 {test} < {args.min_test_hit_at_5}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
