from evals.metrics import citation_precision, parse_ref, ref_matches, score_retrieval


def test_parse_ref():
    assert parse_ref("pit:22:9:3") == ("pit", "22", "9", "3")
    assert parse_ref("pit:13::8") == ("pit", "13", None, "8")
    assert parse_ref("ryczalt:12") == ("ryczalt", "12", None, None)


def test_containing_chunk_matches_but_sibling_does_not():
    assert ref_matches("pit:22:9:3", "pit", {"art": "22", "ust": "9"})  # whole ustęp contains pkt 3
    assert ref_matches("pit:22:9:3", "pit", {"art": "22", "ust": "9", "pkt": "3"})
    assert not ref_matches("pit:22:9:3", "pit", {"art": "22", "ust": "9", "pkt": "4"})
    assert ref_matches("ryczalt:8:1", "ryczalt", {"art": "8", "ust": "1", "pkt": "3"})  # broader expectation
    assert not ref_matches("pit:22:9", "ryczalt", {"art": "22", "ust": "9"})


def test_score_retrieval_and_citation_precision():
    retrieved = [
        ("pit", {"art": "1"}),
        ("pit", {"art": "30c", "ust": "1"}),
        ("pit", {"art": "9a", "ust": "2"}),
    ]
    s = score_retrieval(["pit:30c:1", "pit:9a:2", "pit:6:2"], retrieved, ks=(1, 3))
    assert s.first_relevant_rank == 2
    assert s.hits == {1: False, 3: True}
    assert round(s.recall, 2) == 0.67
    assert (
        citation_precision(["pit:30c:1"], [("pit", {"art": "30c", "ust": "1"}), ("pit", {"art": "1"})]) == 0.5
    )
    assert citation_precision(["pit:30c:1"], []) is None
