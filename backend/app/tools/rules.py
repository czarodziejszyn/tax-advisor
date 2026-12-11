"""Versioned tax rules (backend/rules/<year>.yaml) and money helpers.

Rules are data, not code: each value carries its legal source, and calculators report which values they used
so answers can cite them.
"""

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.config import BACKEND_DIR

RULES_DIR = BACKEND_DIR / "rules"
GROSZ = Decimal("0.01")
ZLOTY = Decimal("1")


def money(x: Decimal | int | float | str) -> Decimal:
    """Round to grosze (contributions, amounts)."""
    return Decimal(str(x)).quantize(GROSZ, rounding=ROUND_HALF_UP)


def zloty(x: Decimal | int | float | str) -> Decimal:
    """Round to full złoty (tax bases and tax amounts, art. 63 Ordynacji podatkowej)."""
    return Decimal(str(x)).quantize(ZLOTY, rounding=ROUND_HALF_UP)


class UnsupportedYear(ValueError):
    pass


@dataclass
class Rules:
    year: int
    data: dict[str, Any]
    used: dict[str, str] = field(default_factory=dict)  # path -> source, filled as values are read
    values: dict[str, str] = field(default_factory=dict)  # path -> value of parameters actually used

    def _node(self, path: str) -> Any:
        node: Any = self.data
        for part in path.split("."):
            node = node[part]
        return node

    def d(self, path: str) -> Decimal:
        """Decimal value at a dotted path; records its source as used."""
        node = self._node(path)
        if isinstance(node, dict) and "value" in node:
            self.used[path] = node.get("source", "")
            node = node["value"]
        self.values[path] = str(node)
        return Decimal(str(node))

    def raw(self, path: str) -> Any:
        return self._node(path)

    def sources(self) -> list[str]:
        return sorted(set(self.used.values()))

    def parameters(self) -> dict[str, str]:
        """Parameters the calculation used (rates as fractions), so answers can quote them verifiably."""
        return dict(sorted(self.values.items()))


@lru_cache
def _load(year: int) -> dict:
    path = RULES_DIR / f"{year}.yaml"
    if not path.exists():
        available = sorted(int(p.stem) for p in RULES_DIR.glob("*.yaml"))
        raise UnsupportedYear(f"Brak parametrów dla roku {year}. Dostępne lata: {available}")
    return yaml.safe_load(path.read_text())


def get_rules(year: int) -> Rules:
    """Fresh Rules object per calculation (so `used` tracks only that calculation)."""
    return Rules(year=year, data=_load(year))


def available_years() -> list[int]:
    return sorted(int(p.stem) for p in Path(RULES_DIR).glob("*.yaml"))
