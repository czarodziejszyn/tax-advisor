"""Feedback loop: turn 👎 answers from production into review items for the eval datasets.

    uv run python -m evals.feedback_review --since-days 7

Pulls `user_feedback` scores of -1 from Langfuse, fetches each trace's root `chat` span (question already
PII-redacted, answer, cited provisions) and appends new items to evals/review/pending.jsonl. A reviewer fills in
`expected_refs` and `key_points` (and fixes the dataset or the code), then moves the item into a dataset file.
Running it again only adds traces it hasn't seen.
"""

import argparse
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.observability.tracing import get_langfuse

REVIEW_FILE = Path(__file__).parent / "review" / "pending.jsonl"


def _trace_id(score: Any) -> str | None:
    subject = getattr(score, "subject", None)
    if subject is None:
        return None
    return subject.id if subject.kind == "trace" else getattr(subject, "trace_id", None)


def negative_feedback(client: Any, since: datetime) -> list[Any]:
    scores, cursor = [], None
    while True:
        page = client.api.scores.get_many(
            name="user_feedback", value_max=-0.5, from_timestamp=since, limit=100, cursor=cursor
        )
        scores.extend(page.data)
        cursor = page.meta.cursor
        if not cursor or not page.data:
            return scores


def review_item(client: Any, score: Any) -> dict | None:
    trace_id = _trace_id(score)
    if not trace_id:
        return None
    spans = client.api.observations.get_many(
        trace_id=trace_id, name="chat", parse_io_as_json=True, limit=1
    ).data
    if not spans:
        return None
    span = spans[0]
    inp = span.input if isinstance(span.input, dict) else {"question": span.input}
    meta = span.metadata if isinstance(span.metadata, dict) else {}
    return {
        "id": f"fb-{trace_id[:12]}",
        "type": "answer",
        "split": "review",
        "status": "needs_review",
        "question": inp.get("question", ""),
        "model_answer": span.output,
        "cited": meta.get("cited", []),
        "warnings": {k: meta[k] for k in ("ungrounded_numbers", "invalid_citations") if meta.get(k)},
        "user_comment": getattr(score, "comment", None),
        "trace_id": trace_id,
        "created": span.start_time.isoformat() if getattr(span, "start_time", None) else None,
        # to be filled in by the reviewer:
        "expected_refs": [],
        "key_points": [],
        "topic": "",
        "difficulty": "",
    }


def collect(client: Any, since: datetime, review_file: Path = REVIEW_FILE) -> int:
    review_file.parent.mkdir(parents=True, exist_ok=True)
    seen = set()
    if review_file.exists():
        seen = {json.loads(line)["trace_id"] for line in review_file.read_text().splitlines() if line.strip()}
    added = 0
    with review_file.open("a") as f:
        for score in negative_feedback(client, since):
            if _trace_id(score) in seen:
                continue
            item = review_item(client, score)
            if item and item["question"]:
                f.write(json.dumps(item, ensure_ascii=False, default=str) + "\n")
                seen.add(item["trace_id"])
                added += 1
    return added


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--since-days", type=int, default=7)
    args = p.parse_args()
    if not get_settings().tracing_enabled:
        print(
            "Langfuse keys are not configured (LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY).", file=sys.stderr
        )
        return 1
    added = collect(get_langfuse(), datetime.now(UTC) - timedelta(days=args.since_days))
    print(f"Added {added} item(s) to {REVIEW_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
