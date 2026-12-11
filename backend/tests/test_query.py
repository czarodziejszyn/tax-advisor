from app.retrieval.query import LegalRef, analyze, extract_refs


def test_extracts_refs_with_act_binding():
    refs = extract_refs("Co mówi art. 22 ust. 9 pkt 3 ustawy o PIT oraz art. 12 ustawy o ryczałcie?")
    assert refs == [LegalRef("22", "9", "3", "pit"), LegalRef("12", None, None, "ryczalt")]


def test_ref_variants():
    assert extract_refs("art.30c ust.2")[0] == LegalRef("30c", "2", None, None)
    assert extract_refs("Art. 9a") == [LegalRef("9a")]


def test_concepts_and_glossary():
    q = analyze("Czy na podatku liniowym mogę odliczyć składkę zdrowotną?")
    assert LegalRef("30c", "1", None, "pit") in q.concept_refs
    assert "składki na ubezpieczenie zdrowotne" in q.lexical_text


def test_act_hints():
    assert analyze("Jaka stawka ryczałtu dla programisty?").acts == ["ryczalt"]
    assert analyze("Ile wynosi kwota wolna?").acts == []
