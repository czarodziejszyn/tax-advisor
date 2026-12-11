import json
from datetime import UTC, datetime
from types import SimpleNamespace as NS

from evals.feedback_review import collect


class FakeLangfuse:
    """Duck-typed stand-in for the Langfuse client: scores.get_many (cursor paging) + observations.get_many."""

    def __init__(self):
        scores = [
            NS(subject=NS(kind="trace", id="trace-aaaa-1111"), comment="zły termin"),
            NS(subject=NS(kind="observation", id="obs-1", trace_id="trace-bbbb-2222"), comment=None),
            NS(subject=None, comment="no subject"),
        ]
        pages = {None: (scores[:2], "c1"), "c1": (scores[2:], None)}
        spans = {
            "trace-aaaa-1111": NS(
                input={"question": "Do kiedy oświadczenie o ryczałcie?"},
                output="Do 20 stycznia.",
                metadata={"cited": ["art. 29 ust. 1 ustawy o ryczałcie"], "invalid_citations": []},
                start_time=datetime(2026, 12, 11, tzinfo=UTC),
            ),
            "trace-bbbb-2222": NS(
                input={"question": "Ile ZUS na starcie?"}, output="...", metadata={}, start_time=None
            ),
        }
        self.api = NS(
            scores=NS(
                get_many=lambda **kw: NS(data=pages[kw["cursor"]][0], meta=NS(cursor=pages[kw["cursor"]][1]))
            ),
            observations=NS(
                get_many=lambda **kw: NS(data=[spans[kw["trace_id"]]] if kw["trace_id"] in spans else [])
            ),
        )


def test_collect_writes_review_items_and_dedupes(tmp_path):
    out = tmp_path / "pending.jsonl"
    client = FakeLangfuse()
    assert collect(client, datetime(2026, 12, 1, tzinfo=UTC), out) == 2
    items = [json.loads(line) for line in out.read_text().splitlines()]
    assert [i["trace_id"] for i in items] == ["trace-aaaa-1111", "trace-bbbb-2222"]
    first = items[0]
    assert first["question"].startswith("Do kiedy") and first["user_comment"] == "zły termin"
    assert first["cited"] == ["art. 29 ust. 1 ustawy o ryczałcie"]
    assert first["expected_refs"] == [] and first["status"] == "needs_review"
    # running again adds nothing
    assert collect(client, datetime(2026, 12, 1, tzinfo=UTC), out) == 0
