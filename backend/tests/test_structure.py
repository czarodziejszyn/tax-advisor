from app.ingestion.pdf import Line
from app.ingestion.structure import parse_articles, resolve_versions

L, I = 57.0, 82.0  # left margin, paragraph indent


def ln(text, x=L, bold=False, table=False):
    return Line(text=text, x0=x, bold=bold, page=1, table=table)


def body(*lines):
    # infer_margins needs left to be the most common x and indent the second most common
    return list(lines) + [ln("filler", L)] * 10 + [ln("filler", I)] * 3


def test_article_ust_pkt_hierarchy():
    lines = [
        ln("Rozdział 6", x=236),
        ln("Podstawa obliczenia", x=180),
        ln("Art. 30c. 1. Podatek wynosi 19 %", x=I, bold=True),
        ln("podstawy obliczenia."),
        ln("2. Dochód można pomniejszyć o:", x=I),
        ln("1) składki społeczne;"),
        ln("2) składki zdrowotne:"),
        ln("a) z tytułu działalności,", x=I),
        ln("Art. 30d. Tekst bez ustępów.", x=I, bold=True),
    ]
    arts = parse_articles(lines + [ln("x")] * 5)
    a = arts[0]
    assert a.num == "30c"
    assert a.chapter == "Rozdział 6 — Podstawa obliczenia"
    assert [u.num for u in a.ust] == ["1", "2"]
    assert a.ust[0].intro.startswith("Podatek wynosi 19 % podstawy")
    assert [p.num for p in a.ust[1].pkts] == ["1", "2"]
    assert "a) z tytułu działalności" in a.ust[1].pkts[1].text  # lit stays inside its pkt
    assert arts[1].num == "30d" and arts[1].ust[0].num is None


def test_ust_without_space_after_number():
    arts = parse_articles(
        body(ln("Art. 22p. 1.Podatnicy nie zaliczają", x=I, bold=True), ln("2. Drugi ustęp.", x=I))
    )
    assert [u.num for u in arts[0].ust] == ["1", "2"]


def test_continuation_line_starting_with_number_is_not_a_new_ust():
    arts = parse_articles(
        body(
            ln("Art. 5. 1. Coś tam w roku", x=I, bold=True),
            ln("2026. Dalszy ciąg", x=I),  # implausible jump 1 -> 2026
        )
    )
    assert [u.num for u in arts[0].ust] == ["1"]


def test_future_text_dropped_current_bracketed_text_kept():
    lines = resolve_versions(
        [
            ln("obowiązani [w prowadzonej księdze,]<w podatkowej"),
            ln("księdze przychodów> wyodrębnić"),
            ln("<10) nowy punkt od 2027"),
            ln("r.>"),
        ]
    )
    assert [x.text for x in lines] == ["obowiązani w prowadzonej księdze,", "wyodrębnić"]


def test_table_rows_are_appended_and_end_of_act_stops_parsing():
    arts = parse_articles(
        body(
            ln("Art. 27. 1. Według skali:", x=I, bold=True),
            ln("120 000 | 12 % minus kwota zmniejszająca podatek 3600 zł", x=76, table=True),
            ln("Ustawa została ogłoszona w dniu 10 września 1991 r.", x=65, table=True),
            ln("WYKAZ STAWEK", x=175, table=True),
        )
    )
    assert "12 % minus kwota zmniejszająca" in arts[0].ust[0].intro
    assert "WYKAZ" not in arts[0].ust[0].intro and "filler" not in arts[0].ust[0].intro
