"""PII detection and redaction for Polish identifiers.

Redaction runs before the question reaches retrieval, the LLM (free-tier providers may train on inputs)
or Langfuse traces. Identifiers with checksums (PESEL, NIP, IBAN, ID card) are redacted when the checksum is
valid or when a keyword names them ("PESEL: ..."), which keeps false positives on amounts near zero while
still catching mistyped numbers the user explicitly labels.
"""

import re
from collections import Counter
from dataclasses import dataclass, field

_KEYWORD_WINDOW = 25


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def valid_pesel(s: str) -> bool:
    d = _digits(s)
    if len(d) != 11:
        return False
    weights = (1, 3, 7, 9, 1, 3, 7, 9, 1, 3)
    check = (10 - sum(int(a) * w for a, w in zip(d, weights, strict=False)) % 10) % 10
    return check == int(d[10])


def valid_nip(s: str) -> bool:
    d = _digits(s)
    if len(d) != 10:
        return False
    weights = (6, 5, 7, 2, 3, 4, 5, 6, 7)
    check = sum(int(a) * w for a, w in zip(d, weights, strict=False)) % 11
    return check != 10 and check == int(d[9])


def valid_iban_pl(s: str) -> bool:
    d = _digits(s)
    if len(d) != 26:
        return False
    rearranged = d[2:] + "2521" + d[:2]  # "PL" -> 25 21, moved behind the BBAN
    return int(rearranged) % 97 == 1


def valid_id_card(s: str) -> bool:
    """Polish ID card (dowód osobisty): 3 letters + 6 digits, the first digit is the check digit."""
    s = s.replace(" ", "").upper()
    if not re.fullmatch(r"[A-Z]{3}\d{6}", s):
        return False
    values = [ord(c) - 55 for c in s[:3]] + [int(c) for c in s[3:]]
    weights = (7, 3, 1, 0, 7, 3, 1, 7, 3)  # position 4 (check digit) has weight 0
    return sum(v * w for v, w in zip(values, weights, strict=True)) % 10 == values[3]


@dataclass(frozen=True)
class _Rule:
    label: str
    pattern: re.Pattern
    validator: object | None = None  # callable(str) -> bool
    keywords: tuple[str, ...] = ()


_RULES = [
    _Rule("EMAIL", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    _Rule(
        "IBAN",
        re.compile(r"\b(?:PL\s?)?\d{2}(?:[ ]?\d{4}){6}\b", re.IGNORECASE),
        valid_iban_pl,
        ("konto", "konta", "rachunek", "rachunku", "iban", "przelew"),
    ),
    _Rule("PESEL", re.compile(r"(?<!\d)\d{11}(?!\d)"), valid_pesel, ("pesel",)),
    _Rule(
        "NIP",
        re.compile(r"(?<!\d)(?:\d{3}-\d{3}-\d{2}-\d{2}|\d{3}-\d{2}-\d{2}-\d{3}|\d{10})(?!\d)"),
        valid_nip,
        ("nip",),
    ),
    _Rule("DOWOD", re.compile(r"\b[A-Za-z]{3}\s?\d{6}\b"), valid_id_card, ("dowód", "dowodu", "dowod")),
    # Phone: +48 prefix, or 9 digits in 3-3-3 groups starting with a mobile/landline digit. Never followed by
    # a currency / percent / thousands marker, so "500 000 000 zł" is not a phone number.
    _Rule(
        "TELEFON",
        re.compile(
            r"(?<!\d)(?<![,.]\d)(?:\+48[ -]?\d{3}[ -]?\d{3}[ -]?\d{3}|[4-8]\d{2}[ -]\d{3}[ -]\d{3}|[4-8]\d{8})"
            r"(?!\d|[,.]\d|\s*(?:zł|zl|pln|%|tys|mln|euro|eur))",
            re.IGNORECASE,
        ),
    ),
]


@dataclass
class Redaction:
    text: str
    found: Counter = field(default_factory=Counter)  # label -> count

    @property
    def redacted(self) -> bool:
        return bool(self.found)


def _keyword_near(text: str, start: int, keywords: tuple[str, ...]) -> bool:
    window = text[max(0, start - _KEYWORD_WINDOW) : start].lower()
    return any(k in window for k in keywords)


def redact(text: str) -> Redaction:
    found: Counter = Counter()
    for rule in _RULES:

        def repl(m: re.Match, rule: _Rule = rule, src: str = text) -> str:
            raw = m.group(0)
            if rule.validator and not (rule.validator(raw) or _keyword_near(src, m.start(), rule.keywords)):
                return raw
            found[rule.label] += 1
            return f"[{rule.label}]"

        text = rule.pattern.sub(repl, text)
    return Redaction(text=text, found=found)
