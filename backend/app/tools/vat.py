"""VAT subjective exemption (zwolnienie podmiotowe, art. 113 ustawy o VAT) check."""

import calendar
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.tools.rules import get_rules, money


class VatInput(BaseModel):
    """Czy przedsiębiorca może korzystać ze zwolnienia podmiotowego z VAT (limit sprzedaży)."""

    model_config = ConfigDict(extra="forbid")  # a misspelled argument must fail, not be ignored

    year: int = Field(2026, description="Rok podatkowy")
    sales_so_far: Decimal = Field(
        Decimal(0), ge=0, description="Wartość sprzedaży netto od początku roku w zł"
    )
    expected_annual_sales: Decimal | None = Field(
        None, ge=0, description="Przewidywana sprzedaż w całym roku"
    )
    prior_year_sales: Decimal | None = Field(
        None, ge=0, description="Sprzedaż w poprzednim roku (jeśli działał)"
    )
    business_start: date | None = Field(None, description="Data rozpoczęcia działalności, jeśli w tym roku")
    excluded_activity: bool = Field(
        False,
        description="Czy wykonuje czynności wyłączone ze zwolnienia (art. 113 ust. 13, m.in. usługi prawnicze, "
        "doradcze, jubilerskie, sprzedaż niektórych towarów)",
    )


def vat_exemption_check(inp: VatInput) -> dict:
    r = get_rules(inp.year)
    limit = r.d("vat.exemption_limit")
    notes = []

    if inp.business_start and inp.business_start.year == inp.year:
        days_in_year = 366 if calendar.isleap(inp.year) else 365
        days_left = (date(inp.year, 12, 31) - inp.business_start).days + 1
        limit = money(limit * days_left / days_in_year)
        notes.append(
            f"Działalność rozpoczęta w trakcie roku: limit proporcjonalny ({days_left}/{days_in_year} dni)."
        )

    if inp.excluded_activity:
        return {
            "rok": inp.year,
            "limit": limit,
            "zwolnienie_mozliwe": False,
            "uwagi": notes + ["Czynności z art. 113 ust. 13 wyłączają zwolnienie niezależnie od obrotu."],
            "parametry": r.parameters(),
            "zrodla": r.sources(),
        }

    reasons = []
    if inp.prior_year_sales is not None and inp.prior_year_sales > r.d("vat.exemption_limit"):
        reasons.append("sprzedaż w poprzednim roku przekroczyła limit")
    projected = inp.expected_annual_sales if inp.expected_annual_sales is not None else inp.sales_so_far
    if inp.sales_so_far > limit:
        reasons.append(
            "sprzedaż od początku roku przekroczyła limit (zwolnienie traci moc od czynności, "
            "którą przekroczono limit)"
        )
    elif projected > limit:
        notes.append(
            "Przewidywana sprzedaż przekroczy limit — po przekroczeniu konieczna rejestracja jako "
            "czynny podatnik VAT."
        )

    return {
        "rok": inp.year,
        "limit": limit,
        "sprzedaz_od_poczatku_roku": money(inp.sales_so_far),
        "pozostalo_do_limitu": money(max(limit - inp.sales_so_far, Decimal(0))),
        "zwolnienie_mozliwe": not reasons,
        "powody_utraty": reasons,
        "uwagi": notes
        + [
            "Do limitu nie wlicza się m.in. sprzedaży środków trwałych i niektórych czynności "
            "zwolnionych przedmiotowo (art. 113 ust. 2)."
        ],
        "parametry": r.parameters(),
        "zrodla": r.sources(),
    }
