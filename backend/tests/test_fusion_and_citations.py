from app.orchestrator.chat import parse_citations
from app.retrieval.search import rrf_fuse


def test_rrf_rewards_agreement_and_weights():
    fused = rrf_fuse({"vector": [1, 2, 3], "lexical": [3, 1, 4]}, k=60)
    assert [cid for cid, _, _ in fused][:2] == [1, 3]
    assert fused[0][2] == {"vector": 1, "lexical": 2}

    weighted = rrf_fuse({"vector": [1, 2], "exact_ref": [2]}, k=60, weights={"exact_ref": 2.0})
    assert weighted[0][0] == 2


def test_parse_citations_valid_invalid_ordered_unique():
    valid, invalid = parse_citations("Stawka 19 % [2]. Limit [1][2]. Zmyślone [9].", n_sources=3)
    assert valid == [2, 1]
    assert invalid == [9]
