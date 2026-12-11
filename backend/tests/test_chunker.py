from app.ingestion.chunker import chunk_articles
from app.ingestion.structure import Article, Pkt, Ust


def test_short_ust_is_one_chunk_with_label_and_header():
    art = Article(num="30c", chapter="Rozdział 6", ust=[Ust(num="1", intro="Podatek wynosi 19 %.")])
    [c] = chunk_articles([art], citation_suffix="ustawy o PIT", act_name="Ustawa o PIT")
    assert c.ref_label == "art. 30c ust. 1 ustawy o PIT"
    assert c.ref_path == {"art": "30c", "ust": "1"}
    assert c.text == "Art. 30c. 1. Podatek wynosi 19 %."
    assert c.embed_text.startswith("Ustawa o PIT — art. 30c ust. 1 — Rozdział 6\n")


def test_long_ust_split_per_pkt_with_intro_and_repealed_skipped():
    pkts = [Pkt(num=str(i), text="przychody " + "x" * 400) for i in range(1, 6)] + [
        Pkt(num="6", text="(uchylony)")
    ]
    art = Article(
        num="21",
        chapter=None,
        ust=[
            Ust(num="1", intro="Wolne od podatku dochodowego są:", pkts=pkts),
            Ust(num="2", intro="(uchylony)"),
        ],
    )
    chunks = chunk_articles([art], citation_suffix="ustawy o PIT", act_name="Ustawa o PIT")
    assert [c.ref_label for c in chunks] == [f"art. 21 ust. 1 pkt {i} ustawy o PIT" for i in range(1, 6)]
    assert all(c.text.startswith("Art. 21. 1. Wolne od podatku dochodowego są:\n") for c in chunks)
