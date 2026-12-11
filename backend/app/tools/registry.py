"""Calculator tools: one registry serving both the LLM (function calling) and the REST API.

Input models are the single source of truth: the JSON schema sent to the model is derived from them and
simplified to the subset all providers accept (Gemini rejects `anyOf`, `$ref`, string-or-number decimals).
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import BaseModel, ValidationError

from app.tools.contracts import DzieloInput, ZlecenieInput, calc_umowa_o_dzielo, calc_umowa_zlecenie
from app.tools.jdg import JdgInput, compare_jdg_tax_forms
from app.tools.rules import UnsupportedYear
from app.tools.vat import VatInput, vat_exemption_check
from app.tools.zus import ZusInput, calc_zus_jdg


@dataclass(frozen=True)
class Tool:
    name: str
    slug: str  # REST path segment
    description: str
    input_model: type[BaseModel]
    fn: Callable[[Any], dict]


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in [
        Tool(
            "compare_jdg_tax_forms",
            "jdg-tax-forms",
            "Oblicza i porównuje roczny podatek, składki ZUS, składkę zdrowotną i kwotę na rękę dla JDG na skali "
            "podatkowej, podatku liniowym i ryczałcie. Używaj zawsze, gdy użytkownik pyta o konkretne kwoty, "
            "wybór formy opodatkowania lub ile zapłaci.",
            JdgInput,
            compare_jdg_tax_forms,
        ),
        Tool(
            "calc_zus_jdg",
            "zus-jdg",
            "Oblicza miesięczne składki ZUS przedsiębiorcy (emerytalna, rentowa, chorobowa, wypadkowa, "
            "Fundusz Pracy) dla etapu: ulga na start, preferencyjny ZUS, Mały ZUS Plus, pełny ZUS, "
            "oraz minimalną składkę zdrowotną. Nie wymaga przychodu.",
            ZusInput,
            calc_zus_jdg,
        ),
        Tool(
            "calc_umowa_zlecenie",
            "umowa-zlecenie",
            "Oblicza składki ZUS, składkę zdrowotną, zaliczkę na PIT i kwotę netto z umowy zlecenia, "
            "z uwzględnieniem ulgi dla młodych, statusu studenta i zbiegu tytułów.",
            ZlecenieInput,
            calc_umowa_zlecenie,
        ),
        Tool(
            "calc_umowa_o_dzielo",
            "umowa-o-dzielo",
            "Oblicza koszty uzyskania przychodu (20% lub 50% autorskie), zaliczkę na PIT i kwotę netto z umowy "
            "o dzieło.",
            DzieloInput,
            calc_umowa_o_dzielo,
        ),
        Tool(
            "vat_exemption_check",
            "vat-exemption",
            "Sprawdza, czy przedsiębiorca mieści się w limicie zwolnienia podmiotowego z VAT (art. 113), "
            "także przy rozpoczęciu działalności w trakcie roku.",
            VatInput,
            vat_exemption_check,
        ),
    ]
}
TOOLS_BY_SLUG = {t.slug: t for t in TOOLS.values()}


def _simplify(schema: dict, defs: dict) -> dict:
    if "$ref" in schema:
        out = _simplify(defs[schema["$ref"].split("/")[-1]], defs)
        if "description" in schema:  # field description sits next to the $ref
            out["description"] = schema["description"]
        if schema.get("default") is not None:
            out["description"] = f"{out.get('description', '')} (domyślnie: {schema['default']})".strip()
        return out
    if "anyOf" in schema:
        options = [o for o in schema["anyOf"] if o.get("type") != "null"]
        types = {o.get("type") for o in options}
        if types >= {"number", "string"} or types == {"number"}:  # pydantic Decimal
            base = {"type": "number"}
        else:
            base = _simplify(options[0], defs)
        out = {**base}
    else:
        out = {k: v for k, v in schema.items() if k in ("type", "enum", "format")}
        if out.get("format") not in (None, "date"):
            out.pop("format")
    if "description" in schema:
        out["description"] = schema["description"]
    if "enum" in schema:
        out["enum"] = schema["enum"]
        out.setdefault("type", "string")
    if "default" in schema and schema["default"] is not None:
        out["description"] = f"{out.get('description', '')} (domyślnie: {schema['default']})".strip()
    return out


def tool_json_schema(model: type[BaseModel]) -> dict:
    raw = model.model_json_schema()
    defs = raw.get("$defs", {})
    props = {name: _simplify(p, defs) for name, p in raw["properties"].items()}
    return {"type": "object", "properties": props, "required": raw.get("required", [])}


def llm_tools() -> list[dict]:
    """OpenAI-style tool definitions (LiteLLM translates them per provider)."""
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": tool_json_schema(t.input_model),
            },
        }
        for t in TOOLS.values()
    ]


def to_jsonable(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [to_jsonable(v) for v in obj]
    return obj


def run_tool(name: str, arguments: dict | str) -> dict:
    """Validate arguments and run a calculator. Errors are returned (not raised) so the LLM can recover."""
    tool = TOOLS.get(name)
    if tool is None:
        return {"error": f"Nieznane narzędzie: {name}"}
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else arguments
        inp = tool.input_model.model_validate(args or {})
        return to_jsonable(tool.fn(inp))
    except ValidationError as e:
        return {
            "error": "Nieprawidłowe parametry",
            "details": to_jsonable(e.errors(include_url=False, include_context=False)),
        }
    except (UnsupportedYear, ValueError, json.JSONDecodeError) as e:
        return {"error": str(e)}
