"""Query analysis: explicit legal references, act hints, and colloquial → legal term expansion."""

import re
from dataclasses import dataclass, field

_REF_RE = re.compile(
    r"\bart\.?\s*(?P<art>\d+[a-z]{0,3}[⁰¹²³⁴⁵⁶⁷⁸⁹]*)"
    r"(?:\s*(?:ust\.?|§)\s*(?P<ust>\d+[a-z]{0,3}[⁰¹²³⁴⁵⁶⁷⁸⁹]*))?"
    r"(?:\s*pkt\.?\s*(?P<pkt>\d+[a-z]{0,3}[⁰¹²³⁴⁵⁶⁷⁸⁹]*))?",
    re.IGNORECASE,
)

# Hints that a question (or a reference in it) is about a specific act.
_ACT_HINTS: dict[str, tuple[str, ...]] = {
    "ryczalt": (
        "ryczał",
        "ustawy o zryczałtowanym",
        "ustawa o zryczałtowanym",
        "karta podatkowa",
        "karty podatkowej",
    ),
    "pit": ("ustawy o pit", "ustawa o pit", "updof", "u.p.d.o.f", "podatku dochodowym od osób fizycznych"),
    # Explicit act names only: a hint also restricts retrieval to that act.
    "vat": ("ustawy o vat", "ustawa o vat", "ustawie o vat", "podatku od towarów i usług"),
    "sus": ("systemie ubezpieczeń społecznych", "ustawy o sus", "ustawa o sus"),
    "zdrowotna": ("świadczeniach opieki zdrowotnej",),
    "pp": ("prawa przedsiębiorców", "prawo przedsiębiorców", "prawie przedsiębiorców"),
    "kc": ("kodeksu cywilnego", "kodeks cywilny", "kodeksie cywilnym", "k.c."),
}

# Colloquial phrases → legal vocabulary used in the acts. Expands only the lexical (BM25-like) query;
# the vector query keeps the user's wording. Keys are matched case-insensitively as substrings.
GLOSSARY: dict[str, str] = {
    "liniow": "podatek liniowy 19 % art. 30c",
    "skala": "skala podatkowa art. 27",
    "kwota woln": "kwota zmniejszająca podatek",
    "ulga dla młodych": "art. 21 ust. 1 pkt 148 wolne od podatku przychody do ukończenia 26. roku życia",
    "przed 26": "art. 21 ust. 1 pkt 148 ukończenia 26. roku życia",
    "ip box": "kwalifikowane prawa własności intelektualnej 5 % art. 30ca",
    "zlecen": "umowy zlecenia działalność wykonywana osobiście art. 13 pkt 8",
    "o dzieło": "umowy o dzieło art. 13 pkt 8 koszty uzyskania przychodów 20 %",
    "koszty autorskie": "prawa autorskie twórcy 50 % koszty uzyskania przychodów art. 22 ust. 9 pkt 3",
    "50%": "prawa autorskie 50 % koszty uzyskania przychodów art. 22 ust. 9",
    "50 %": "prawa autorskie 50 % koszty uzyskania przychodów art. 22 ust. 9",
    "zdrowotn": "składki na ubezpieczenie zdrowotne",
    "zus": "składki na ubezpieczenia społeczne",
    "b2b": "pozarolnicza działalność gospodarcza",
    "jdg": "pozarolnicza działalność gospodarcza",
    "firm": "pozarolnicza działalność gospodarcza",
    "działalnoś": "pozarolnicza działalność gospodarcza",
    "zmienić form": "oświadczenie o wyborze opodatkowania termin 20 lutego",
    "zmiana form": "oświadczenie o wyborze opodatkowania termin 20 lutego",
    "wspólnie z żon": "wspólne opodatkowanie małżonków art. 6",
    "wspólnie z męż": "wspólne opodatkowanie małżonków art. 6",
    "z małżonk": "wspólne opodatkowanie małżonków art. 6",
    "zaliczk": "zaliczki na podatek miesięczne kwartalne",
    "pit-28": "ryczałt zeznanie roczne",
    "pit-36l": "podatek liniowy zeznanie roczne art. 30c",
    "pit-36": "zeznanie roczne art. 45",
    "pit-11": "informacja płatnika art. 42",
    "samoch": "samochód osobowy koszty uzyskania przychodów",
    "programist": "usługi związane z oprogramowaniem PKWiU 62.01",
    "it ": "usługi związane z oprogramowaniem PKWiU 62.01",
    "amortyz": "odpisy amortyzacyjne środki trwałe",
    "dzieci": "ulga prorodzinna art. 27f",
    "darowizn": "darowizny odliczenie art. 26",
    "internet": "wydatki za użytkowanie sieci Internet",
    "wolny zaw": "wolny zawód",
    "najem": "najem prywatny ryczałt",
}


@dataclass(frozen=True)
class LegalRef:
    art: str
    ust: str | None = None
    pkt: str | None = None
    act: str | None = None  # act key if the reference names an act

    def __str__(self) -> str:
        s = f"art. {self.art}"
        if self.ust:
            s += f" ust. {self.ust}"
        if self.pkt:
            s += f" pkt {self.pkt}"
        return s


def _r(act: str, art: str, ust: str | None = None, pkt: str | None = None) -> LegalRef:
    return LegalRef(art=art, ust=ust, pkt=pkt, act=act)


# Colloquial concept → the provisions that govern it. Acts rarely use everyday terms ("podatek liniowy",
# "ulga dla młodych"), so neither BM25 nor embeddings reliably bridge the gap. These pointers form their own
# ranking in RRF (weaker than an explicitly cited article). Every entry is verified by tests/test_concepts.py.
CONCEPT_REFS: dict[str, list[LegalRef]] = {
    "liniow": [_r("pit", "30c", "1"), _r("pit", "9a", "2")],
    "19%": [_r("pit", "30c", "1")],
    "19 %": [_r("pit", "30c", "1")],
    "skal": [_r("pit", "27", "1")],
    "kwota woln": [_r("pit", "27", "1")],
    "kwoty woln": [_r("pit", "27", "1")],
    "ulga dla młodych": [_r("pit", "21", "1", "148")],
    "ulgi dla młodych": [_r("pit", "21", "1", "148")],
    "26 rok": [_r("pit", "21", "1", "148")],
    "26 lat": [_r("pit", "21", "1", "148")],
    "26. rok": [_r("pit", "21", "1", "148")],
    "ip box": [_r("pit", "30ca", "1"), _r("pit", "30ca", "2")],
    "koszty autorskie": [_r("pit", "22", "9", "3"), _r("pit", "22", "9a")],
    "autorsk": [_r("pit", "22", "9", "3"), _r("pit", "22", "9a")],
    "zlecen": [_r("pit", "13", None, "8"), _r("pit", "22", "9", "4")],
    "o dzieło": [_r("pit", "13", None, "8"), _r("pit", "22", "9", "4")],
    "programist": [_r("ryczalt", "12", "1", "2b")],
    "stawk ryczałt": [_r("ryczalt", "12", "1")],
    "stawka ryczałt": [_r("ryczalt", "12", "1")],
    "wolny zaw": [_r("ryczalt", "12", "1", "1"), _r("ryczalt", "4", "1", "11")],
    "wolnych zaw": [_r("ryczalt", "12", "1", "1"), _r("ryczalt", "4", "1", "11")],
    "zmienić form": [_r("ryczalt", "9", "1"), _r("pit", "9a", "2")],
    "zmiana form": [_r("ryczalt", "9", "1"), _r("pit", "9a", "2")],
    "zmiany form": [_r("ryczalt", "9", "1"), _r("pit", "9a", "2")],
    "wybór form": [_r("ryczalt", "9", "1"), _r("pit", "9a", "2")],
    "wspólnie z żon": [_r("pit", "6", "2")],
    "wspólnie z męż": [_r("pit", "6", "2")],
    "z małżonk": [_r("pit", "6", "2")],
    "ulga na dziec": [_r("pit", "27f", "1")],
    "ulgi na dziec": [_r("pit", "27f", "1")],
    "termin zeznani": [_r("pit", "45", "1")],
    "zeznanie roczn": [_r("pit", "45", "1")],
}


@dataclass
class AnalyzedQuery:
    text: str
    refs: list[LegalRef] = field(default_factory=list)
    concept_refs: list[LegalRef] = field(default_factory=list)
    acts: list[str] = field(default_factory=list)  # act keys hinted by the question (may be empty = all)
    lexical_text: str = ""  # question + glossary expansions


def detect_acts(text: str) -> list[str]:
    low = text.lower()
    return [key for key, hints in _ACT_HINTS.items() if any(h in low for h in hints)]


def extract_refs(text: str) -> list[LegalRef]:
    refs: list[LegalRef] = []
    for m in _REF_RE.finditer(text):
        # An act named right after the reference ("art. 12 ustawy o ryczałcie") binds to it; look only up to
        # the next reference and take the nearest act name.
        tail = text[m.end() : m.end() + 60]
        if nxt := re.search(r"\bart\.", tail, re.IGNORECASE):
            tail = tail[: nxt.start()]
        low = tail.lower()
        positions = {
            key: min((low.find(h) for h in hints if h in low), default=-1)
            for key, hints in _ACT_HINTS.items()
        }
        acts = sorted((p, k) for k, p in positions.items() if p >= 0)
        acts = [k for _, k in acts]
        ref = LegalRef(
            art=m.group("art").lower(),
            ust=(m.group("ust") or None) and m.group("ust").lower(),
            pkt=(m.group("pkt") or None) and m.group("pkt").lower(),
            act=acts[0] if acts else None,
        )
        if ref not in refs:
            refs.append(ref)
    return refs


def expand_glossary(text: str) -> str:
    low = f"{text.lower()} "
    extra = [v for k, v in GLOSSARY.items() if k in low]
    return " ".join([text, *dict.fromkeys(extra)])


def concept_refs(text: str) -> list[LegalRef]:
    low = text.lower()
    out: list[LegalRef] = []
    for key, refs in CONCEPT_REFS.items():
        if key in low:
            out.extend(r for r in refs if r not in out)
    return out


def analyze(text: str) -> AnalyzedQuery:
    return AnalyzedQuery(
        text=text,
        refs=extract_refs(text),
        concept_refs=concept_refs(text),
        acts=detect_acts(text),
        lexical_text=expand_glossary(text),
    )
