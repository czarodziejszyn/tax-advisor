"""Parse body lines of a Polish act into Rozdział → Art. → ust. → pkt.

Indentation is the main signal and differs per PDF, so margins are inferred from the data:
- `left`   (most common x): continuation lines and pkt labels "1)"
- `indent` (2nd most common x, ≈left+25): ustęp starts "2." and lit labels "a)"
Deeper levels (lit, tiret) are kept inside the text of their pkt/ustęp.
"""

import re
from collections import Counter
from dataclasses import dataclass, field, replace

from app.ingestion.pdf import Line

MARGIN_TOLERANCE = 6.0

_NUM = r"\d+[a-z]*[⁰¹²³⁴⁵⁶⁷⁸⁹]*"  # 30c, 627¹ (Kodeks cywilny uses superscript article numbers)
ARTICLE_RE = re.compile(rf"^Art\.\s*({_NUM})\.\s*(.*)$")
# The space after "1." is sometimes missing in the source ("Art. 22p. 1.Podatnicy").
UST_RE = re.compile(r"^(\d+[a-z]{0,3}[⁰¹²³⁴⁵⁶⁷⁸⁹]*)\.\s*([A-ZĄĆĘŁŃÓŚŹŻ(„\[].*)$")
# Codes (Kodeks cywilny) divide articles into paragraphs: "§ 1. Przez umowę zlecenia ..."
PAR_RE = re.compile(r"^§\s*(\d+[a-z]{0,3}[⁰¹²³⁴⁵⁶⁷⁸⁹]*)\.\s*(.*)$")
PKT_RE = re.compile(r"^(\d+[a-z]{0,3}[⁰¹²³⁴⁵⁶⁷⁸⁹]*)\)\s*(.*)$")
CHAPTER_RE = re.compile(r"^(Rozdział|DZIAŁ|Dział)\s+([0-9IVXLC]+[a-z]*)\s*$")
# The act's own text ends here; appendices (tables) follow.
END_OF_ACT_RE = re.compile(r"^(Ustawa została ogłoszona|Załącznik(i)? (nr \d+ )?do ustawy|WYKAZ |TABELA )")
REPEALED_RE = re.compile(r"^\(?(uchylony|uchylona|uchylone|pominięty|pominięta|pominięte)\)?[.;]?$")


@dataclass
class Pkt:
    num: str
    text: str = ""


@dataclass
class Ust:
    num: str | None  # None when the article has no numbered ustępy
    intro: str = ""
    pkts: list[Pkt] = field(default_factory=list)
    marker: str = "ust."  # "§" for paragraphs of codes


@dataclass
class Article:
    num: str
    chapter: str | None
    ust: list[Ust] = field(default_factory=list)


def is_repealed(text: str) -> bool:
    return bool(REPEALED_RE.match(text.strip()))


def _num_key(num: str) -> int:
    m = re.match(r"\d+", num)
    return int(m.group()) if m else 0


def _append(base: str, line: str) -> str:
    if not base:
        return line
    # Keep real hyphens of compounds split across lines ("mechaniczno-" + "biologicznych").
    if base.endswith("-") and base[-2:-1].isalpha():
        return base + line
    return base + " " + line


def infer_margins(lines: list[Line]) -> tuple[float, float]:
    counts = Counter(round(line.x0) for line in lines)
    (left, _), *rest = counts.most_common()
    indent = next((x for x, _ in rest if left + 15 <= x <= left + 35), left + 25)
    return float(left), float(indent)


def resolve_versions(lines: list[Line]) -> list[Line]:
    """Kancelaria Sejmu marks pending amendments as "[text in force now]<text in force from a later date>".
    We index the law as it stands today: keep bracketed text (without brackets), drop <future> text.
    Future text can span several lines, so the state is carried across lines."""
    out: list[Line] = []
    in_future = False
    for line in lines:
        kept = []
        for ch in line.text:
            if ch == "<":
                in_future = True
            elif ch == ">":
                in_future = False
            elif not in_future and ch not in "[]":
                kept.append(ch)
        text = re.sub(r"\s+", " ", "".join(kept)).strip()
        if text:
            out.append(replace(line, text=text))
    return out


def parse_articles(lines: list[Line]) -> list[Article]:
    lines = resolve_versions(lines)
    left, indent = infer_margins(lines)
    articles: list[Article] = []
    chapter: str | None = None
    pending_chapter: list[str] | None = None  # collecting chapter title lines

    art: Article | None = None
    ust: Ust | None = None
    pkt: Pkt | None = None

    def near(x: float, target: float) -> bool:
        return abs(x - target) <= MARGIN_TOLERANCE

    for line in lines:
        text = line.text

        if END_OF_ACT_RE.match(text):
            break
        if text.isdigit() and line.x0 > indent + 200:  # stray page/position numbers in the margin
            continue

        if line.table:  # table rows never start structural units
            if art is not None and ust is not None:
                if pkt is not None:
                    pkt.text = _append(pkt.text, text)
                else:
                    ust.intro = _append(ust.intro, text)
            continue

        m_chap = CHAPTER_RE.match(text)
        if m_chap and not line.bold and line.x0 > indent + 40:  # centred heading
            pending_chapter = [f"{m_chap.group(1).capitalize()} {m_chap.group(2)}"]
            continue

        m_art = ARTICLE_RE.match(text) if line.bold else None
        if m_art:
            if pending_chapter is not None:
                chapter = " — ".join([pending_chapter[0], " ".join(pending_chapter[1:])]).strip(" —")
                pending_chapter = None
            art = Article(num=m_art.group(1), chapter=chapter)
            articles.append(art)
            rest = m_art.group(2)
            if m_par := PAR_RE.match(rest):
                ust = Ust(num=m_par.group(1), intro=m_par.group(2), marker="§")
            elif m_ust := UST_RE.match(rest):
                ust = Ust(num=m_ust.group(1), intro=m_ust.group(2))
            else:
                ust = Ust(num=None, intro=rest)
            art.ust.append(ust)
            pkt = None
            continue

        if pending_chapter is not None:  # chapter title lines (centred, before the first article)
            pending_chapter.append(text)
            continue

        if art is None or ust is None:
            continue  # act title / preamble

        m_par = PAR_RE.match(text) if near(line.x0, indent) else None
        if (
            m_par
            and (ust.marker == "§" or ust.num is None)
            and _is_plausible_next_ust(Ust(num=ust.num or "0"), m_par.group(1))
        ):
            ust = Ust(num=m_par.group(1), intro=m_par.group(2), marker="§")
            art.ust.append(ust)
            pkt = None
            continue

        m_ust = UST_RE.match(text) if near(line.x0, indent) else None
        if m_ust and ust.marker == "ust." and _is_plausible_next_ust(ust, m_ust.group(1)):
            ust = Ust(num=m_ust.group(1), intro=m_ust.group(2))
            art.ust.append(ust)
            pkt = None
            continue

        m_pkt = PKT_RE.match(text) if near(line.x0, left) else None
        if m_pkt:
            pkt = Pkt(num=m_pkt.group(1), text=m_pkt.group(2))
            ust.pkts.append(pkt)
            continue

        if pkt is not None:
            pkt.text = _append(pkt.text, text)
        else:
            ust.intro = _append(ust.intro, text)

    return articles


def _is_plausible_next_ust(current: Ust, candidate: str) -> bool:
    """Guards against continuation lines that happen to start with "12. ".
    Ustępy are monotonic: 1, 2, 2a, 2b, 3, ... (gaps from repealed ones are short)."""
    if current.num is None:
        return False  # an article that starts unnumbered never gets numbered ustępy later
    cur, new = _num_key(current.num), _num_key(candidate)
    return cur <= new <= cur + 3 and candidate != current.num
