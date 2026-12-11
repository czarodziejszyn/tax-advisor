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


def test_paragraph_superscript_and_new_acts():
    assert extract_refs("art. 734 § 1 Kodeksu cywilnego") == [LegalRef("734", "1", None, "kc")]
    assert extract_refs("art. 627¹ k.c.")[0] == LegalRef("627¹", None, None, "kc")
    assert extract_refs("art. 113 ust. 1 ustawy o VAT")[0].act == "vat"
    assert analyze("Co mówi art. 18 Prawa przedsiębiorców o uldze na start?").acts == ["pp"]
    assert analyze("Czy muszę płacić VAT?").acts == []  # loose mention does not restrict retrieval
