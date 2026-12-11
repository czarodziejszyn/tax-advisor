from app.guardrails.legal_refs import check_legal_refs, source_ref

SOURCES = [
    source_ref("pit", {"art": "21", "ust": "1", "pkt": "148"}),
    source_ref("pit", {"art": "22", "ust": "9"}),
    source_ref("ryczalt", {"art": "9", "ust": "1a"}),
]


def test_compatible_mentions_pass():
    ans = (
        "Zwolnienie wynika z art. 21 ust. 1 pkt 148 ustawy o PIT oraz ogólnie art. 21. "
        "Koszty autorskie: art. 22 ust. 9 pkt 3."
    )
    assert check_legal_refs(ans, sources=SOURCES, texts=[]).passed


def test_unbacked_or_mismatched_refs_flagged():
    ans = "Termin wynika z art. 9 ust. 1 ustawy o ryczałcie, a stawka z art. 30c ust. 1 ustawy o PIT."
    res = check_legal_refs(ans, sources=SOURCES, texts=[])
    assert not res.passed
    assert res.unverified == ["art. 9 ust. 1 (ryczalt)", "art. 30c ust. 1 (pit)"]


def test_act_mismatch_and_calculator_sources():
    res = check_legal_refs("Patrz art. 22 ust. 9 ustawy o ryczałcie.", sources=SOURCES, texts=[])
    assert not res.passed  # SOURCES has art. 22 only in the PIT act
    calc = ["art. 113 ust. 1 ustawy o VAT (od 1.01.2026)"]
    assert check_legal_refs("Limit z art. 113 ust. 1 ustawy o VAT.", sources=[], texts=calc).passed
