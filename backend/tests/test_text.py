from app.retrieval.text import stem, stem_tokens, stemmed_text, tsquery_or


def test_inflected_forms_share_a_stem():
    assert stem("przychodów") == stem("przychody")
    assert stem("ryczałtem") == stem("ryczałt")


def test_tokens_with_digits_and_short_tokens_are_not_stemmed():
    # Stempel would turn "30c" into "30córka"
    assert stem("30c") == "30c"
    assert stem("box") == "box"


def test_stopwords_removed_and_acronyms_lowercased():
    toks = stem_tokens("Czy na ZUS i VAT jest ulga?")
    assert "czy" not in toks and "na" not in toks
    assert "zus" in toks and "vat" in toks


def test_tsquery_is_or_of_unique_stems():
    q = tsquery_or("przychody przychodów z najmu")
    assert q is not None
    assert q.count("|") == 1  # two unique stems: przychód, najem
    assert tsquery_or("i w z") is None


def test_document_and_query_side_match():
    doc = stemmed_text("Ryczałt od przychodów ewidencjonowanych wynosi 12 %")
    for tok in tsquery_or("ryczałtu przychód").split(" | "):
        assert tok in doc.split()
