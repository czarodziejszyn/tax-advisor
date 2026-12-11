"""Regression tests on the real ISAP PDFs (skipped if not downloaded: `python -m app.ingestion.run --dry-run`).
Also verifies that every curated concept pointer resolves to an existing provision."""

from collections import Counter
from functools import cache

import pytest

from app.config import get_settings
from app.ingestion.chunker import chunk_articles
from app.ingestion.pdf import extract_lines
from app.ingestion.sources import ACTS
from app.ingestion.structure import parse_articles
from app.retrieval.query import CONCEPT_REFS

RAW = get_settings().data_dir / "raw"
pytestmark = pytest.mark.skipif(
    not all((RAW / f"{k}.pdf").exists() for k in ACTS), reason="act PDFs not downloaded"
)


@cache
def articles(key):
    return {a.num: a for a in parse_articles(extract_lines(RAW / f"{key}.pdf"))}


def provision(key, art, ust=None, pkt=None) -> str:
    a = articles(key)[art]
    u = next(x for x in a.ust if x.num == ust) if ust else a.ust[0]
    if pkt:
        return next(p for p in u.pkts if p.num == pkt).text
    return u.intro


def test_known_provisions():
    assert "19 %" in provision("pit", "30c", "1")
    assert "50 %" in provision("pit", "22", "9", "3")
    assert "20 %" in provision("pit", "22", "9", "4")
    assert "12 % minus kwota zmniejszająca podatek" in provision("pit", "27", "1")  # table content kept
    assert provision("ryczalt", "12", "1", "2b").startswith("12 % przychodów")
    assert "wolnych zawodów" in provision("ryczalt", "12", "1", "1")


def test_no_duplicate_labels_and_no_footnotes():
    for key, src in ACTS.items():
        chunks = chunk_articles(
            list(articles(key).values()), citation_suffix=src.citation_suffix, act_name="x"
        )
        dupes = [k for k, v in Counter(c.ref_label for c in chunks).items() if v > 1]
        assert not dupes, dupes
        assert not any("Zmiany tekstu jednolitego" in c.text for c in chunks)


def test_last_article_has_no_appendix_text():
    for key in ("pit", "ryczalt"):
        last = list(articles(key).values())[-1]
        assert last.num == "58"
        assert "WYKAZ" not in last.ust[0].intro and "|" not in last.ust[0].intro


def test_official_layout_and_codes():
    """Dziennik Ustaw layout (10pt body), superscript article numbers and § paragraphs (Kodeks cywilny)."""
    kc = articles("kc")
    assert kc["627"].ust[0].intro.startswith("Przez umowę o dzieło")
    assert "konsumenta" in kc["22¹"].ust[0].intro and kc["22¹"] is not kc.get("221")
    assert [u.marker for u in kc["734"].ust[:2]] == ["§", "§"]
    assert kc["734"].ust[0].intro.startswith("Przez umowę zlecenia")
    assert "przedsiębiorc" in " ".join(u.intro for u in articles("pp")["5"].ust)


@pytest.mark.parametrize("concept", sorted(CONCEPT_REFS))
def test_concept_refs_exist(concept):
    for r in CONCEPT_REFS[concept]:
        assert provision(r.act, r.art, r.ust, r.pkt), f"{concept} -> {r.act}:{r}"


def test_eval_dataset_refs_exist():
    import json

    from evals.metrics import parse_ref

    datasets = get_settings().data_dir.parent / "evals" / "datasets"
    files = ("phase1.jsonl", "holdout.jsonl", "kb_new_acts.jsonl")
    lines = [ln for p in files for ln in (datasets / p).read_text().splitlines()]
    for line in lines:
        item = json.loads(line)
        for ref in item["expected_refs"]:
            act, art, ust, pkt = parse_ref(ref)
            assert provision(act, art, ust, pkt), f"{item['id']}: {ref}"
