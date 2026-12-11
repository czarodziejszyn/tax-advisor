"""Numeric grounding guardrail.

Every money amount ("12 900 zł", "1,5 tys. zł") and percentage ("19 %") in an answer must come from a
calculator result, a retrieved legal provision, or the user's question. LLMs are unreliable at arithmetic,
and a wrong number in tax advice is the most damaging kind of error, so unsupported numbers are flagged.

Matching is by value with a tolerance for rounding to full złoty (calculators return grosze, answers
often round). Rates from calculators come as fractions (0.12) and also match their percentage form (12 %).
"""

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

# 1 234 567,89 | 1234567.89 | 12,5 | 19  (space / nbsp / narrow nbsp as thousands separator)
_NUM = r"\d{1,3}(?:[   ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?"
_MULT = r"(?:\s*(?P<mult>tys\.|tysięcy|tys|mln|k)\b)?"
AMOUNT_RE = re.compile(rf"(?P<num>{_NUM}){_MULT}\s*(?:zł|złotych|zl|PLN)", re.IGNORECASE)
PERCENT_RE = re.compile(rf"(?P<num>{_NUM})\s*(?:%|procent)", re.IGNORECASE)
# Numbers in user questions often lack units ("240k przychodu", "20 tys. kosztów").
BARE_RE = re.compile(rf"(?P<num>{_NUM}){_MULT}", re.IGNORECASE)

_MULTIPLIERS = {"tys.": 1000, "tys": 1000, "tysięcy": 1000, "k": 1000, "mln": 1_000_000}


def parse_number(raw: str, mult: str | None = None) -> Decimal | None:
    s = re.sub(r"[   ]", "", raw).replace(",", ".")
    if s.count(".") > 1:
        return None
    try:
        value = Decimal(s)
    except InvalidOperation:
        return None
    return value * _MULTIPLIERS.get((mult or "").lower(), 1)


# Numbers that are part of legal references ("art. 22 ust. 9 pkt 3", "Dz. U. poz. 1578") are not values.
_REF_PREFIX_RE = re.compile(r"(?:\b(?:art|ust|pkt|lit|poz|nr|par)\.?|§)\s*$", re.IGNORECASE)


def _extract(regex: re.Pattern, text: str, *, skip_refs: bool = False) -> list[tuple[str, Decimal]]:
    out = []
    for m in regex.finditer(text):
        if skip_refs and _REF_PREFIX_RE.search(text[max(0, m.start() - 8) : m.start()]):
            continue
        v = parse_number(m.group("num"), m.groupdict().get("mult"))
        if v is not None:
            out.append((m.group(0).strip(), v))
    return out


def _values_from_json(obj) -> list[Decimal]:
    vals: list[Decimal] = []
    if isinstance(obj, dict):
        for v in obj.values():
            vals += _values_from_json(v)
    elif isinstance(obj, list):
        for v in obj:
            vals += _values_from_json(v)
    elif isinstance(obj, bool):
        pass
    elif isinstance(obj, int | float):
        vals.append(Decimal(str(obj)))
    elif isinstance(obj, str):
        v = parse_number(obj) if re.fullmatch(r"-?\d+(\.\d+)?", obj) else None
        if v is not None:
            vals.append(v)
        else:  # numbers inside notes/sources text
            vals += [v for _, v in _extract(BARE_RE, obj, skip_refs=True)]
    return vals


@dataclass
class NumericCheck:
    passed: bool
    checked: int
    ungrounded: list[str] = field(default_factory=list)


def allowed_values(*, texts: list[str], tool_results: list[dict]) -> set[Decimal]:
    allowed: set[Decimal] = set()
    for t in texts:
        allowed |= {v for _, v in _extract(BARE_RE, t, skip_refs=True)}
    for res in tool_results:
        for v in _values_from_json(res):
            allowed.add(v)
            if 0 < v < 1:  # fraction → percentage
                allowed.add(v * 100)
    return allowed


def _is_grounded(value: Decimal, allowed: set[Decimal], *, is_amount: bool) -> bool:
    tolerance = Decimal("1") if is_amount else Decimal("0.01")  # rounding to full złoty
    return any(abs(value - a) < tolerance for a in allowed)


def check_numbers(answer: str, *, texts: list[str], tool_results: list[dict]) -> NumericCheck:
    allowed = allowed_values(texts=texts, tool_results=tool_results)
    found = [(raw, v, True) for raw, v in _extract(AMOUNT_RE, answer)]
    found += [(raw, v, False) for raw, v in _extract(PERCENT_RE, answer)]
    ungrounded = [raw for raw, v, is_amount in found if not _is_grounded(v, allowed, is_amount=is_amount)]
    return NumericCheck(passed=not ungrounded, checked=len(found), ungrounded=list(dict.fromkeys(ungrounded)))


def tool_results_as_text(tool_results: list[dict]) -> str:
    return json.dumps(tool_results, ensure_ascii=False)
