"""Social (ZUS) and health contributions of a JDG owner.

Annual model: the whole year in one ZUS stage, contributions summed per calendar month of the tax year.
Health contribution uses the annual-settlement logic: rate × annual income, but not less than the sum of
monthly minimums (January 2026 still uses the previous year's minimum).
"""

from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.tools.rules import Rules, get_rules, money


class ZusStage(StrEnum):
    ULGA_NA_START = "ulga_na_start"  # first 6 months: no social contributions, only health
    PREFERENCYJNY = "preferencyjny"  # next 24 months: base 30% of minimum wage
    MALY_ZUS_PLUS = "maly_zus_plus"  # base from prior-year income
    PELNY = "pelny"  # base 60% of forecast average wage


class TaxForm(StrEnum):
    SKALA = "skala"
    LINIOWY = "liniowy"
    RYCZALT = "ryczalt"


def social_base(
    r: Rules, stage: ZusStage, *, prior_year_income: Decimal | None = None, prior_year_days: int = 365
) -> Decimal:
    if stage == ZusStage.ULGA_NA_START:
        return Decimal(0)
    full = money(r.d("zus.forecast_average_wage") * r.d("zus.full_base_share"))
    preferential = money(r.d("zus.minimum_wage") * r.d("zus.preferential_base_share"))
    if stage == ZusStage.PELNY:
        return full
    if stage == ZusStage.PREFERENCYJNY:
        return preferential
    # Mały ZUS Plus: 50% of average monthly prior-year income, clamped to [preferential, full].
    if prior_year_income is None:
        raise ValueError("Mały ZUS Plus wymaga dochodu z poprzedniego roku (prior_year_income)")
    base = money(prior_year_income / Decimal(prior_year_days) * 30 * Decimal("0.5"))
    return min(max(base, preferential), full)


def monthly_social(r: Rules, base: Decimal, *, sickness: bool) -> dict[str, Decimal]:
    """Monthly social contributions on a given base (each rounded to grosze, as on the ZUS declaration)."""
    if base <= 0:
        return {
            "emerytalna": Decimal(0),
            "rentowa": Decimal(0),
            "chorobowa": Decimal(0),
            "wypadkowa": Decimal(0),
            "fundusz_pracy": Decimal(0),
        }
    out = {
        "emerytalna": money(base * r.d("zus.rates.pension")),
        "rentowa": money(base * r.d("zus.rates.disability_self_employed")),
        "chorobowa": money(base * r.d("zus.rates.sickness")) if sickness else Decimal(0),
        "wypadkowa": money(base * r.d("zus.rates.accident_default")),
    }
    # Fundusz Pracy is due only when the base is at least the minimum wage.
    fp_due = base >= r.d("zus.minimum_wage")
    out["fundusz_pracy"] = money(base * r.d("zus.rates.labour_fund")) if fp_due else Decimal(0)
    return out


def annual_minimum_health(r: Rules) -> Decimal:
    return money(r.d("health.monthly_minimum_january") + 11 * r.d("health.monthly_minimum"))


def ryczalt_health_monthly(r: Rules, annual_revenue: Decimal) -> tuple[Decimal, Decimal]:
    """(monthly base, monthly contribution) for ryczałt, by annual revenue bracket."""
    ref = r.d("health.ryczalt.reference_wage")
    r.used["health.ryczalt.brackets"] = r.raw("health.ryczalt.source")
    for b in r.raw("health.ryczalt.brackets"):
        if b["max_revenue"] is None or annual_revenue <= Decimal(b["max_revenue"]):
            base = money(ref * Decimal(b["base_share"]))
            return base, money(base * r.d("health.scale_rate"))
    raise AssertionError("unreachable: last bracket is open-ended")


def annual_health(
    r: Rules, form: TaxForm, *, income: Decimal, ryczalt_revenue: Decimal | None = None
) -> Decimal:
    """Annual health contribution. `income` = revenue − costs − social contributions (skala/liniowy);
    for ryczałt the bracket is chosen by `ryczalt_revenue` (revenue − social contributions)."""
    if form == TaxForm.RYCZALT:
        assert ryczalt_revenue is not None
        _, monthly = ryczalt_health_monthly(r, ryczalt_revenue)
        return money(monthly * 12)
    rate = r.d("health.scale_rate") if form == TaxForm.SKALA else r.d("health.linear_rate")
    return max(money(max(income, Decimal(0)) * rate), annual_minimum_health(r))


class ZusInput(BaseModel):
    """Miesięczne składki ZUS przedsiębiorcy (JDG) i minimalna składka zdrowotna."""

    model_config = ConfigDict(extra="forbid")  # a misspelled argument must fail, not be ignored

    year: int = Field(2026, description="Rok podatkowy")
    zus_stage: ZusStage = Field(
        ZusStage.PELNY, description="Etap ZUS: ulga_na_start, preferencyjny, maly_zus_plus, pelny"
    )
    sickness_insurance: bool = Field(True, description="Czy opłaca dobrowolne ubezpieczenie chorobowe")
    prior_year_income: Decimal | None = Field(
        None, ge=0, description="Dochód z poprzedniego roku (tylko Mały ZUS Plus)"
    )


def calc_zus_jdg(inp: ZusInput) -> dict:
    r = get_rules(inp.year)
    base = social_base(r, inp.zus_stage, prior_year_income=inp.prior_year_income)
    monthly = monthly_social(r, base, sickness=inp.sickness_insurance)
    total = money(sum(monthly.values()))
    notes = [
        "Składka zdrowotna zależy od formy opodatkowania i dochodu/przychodu; podano minimum dla skali "
        "i liniowego. Dla ryczałtu zależy od progu przychodów."
    ]
    if inp.zus_stage == ZusStage.ULGA_NA_START:
        notes.append("Ulga na start (6 miesięcy): brak składek społecznych, płatna tylko składka zdrowotna.")
    _, ryczalt_low = ryczalt_health_monthly(r, Decimal(0))
    return {
        "rok": inp.year,
        "etap": inp.zus_stage.value,
        "podstawa_miesieczna": base,
        "skladki_spoleczne_miesiecznie": monthly,
        "skladki_spoleczne_razem_miesiecznie": total,
        "skladki_spoleczne_rocznie": money(total * 12),
        "minimalna_skladka_zdrowotna_miesiecznie": r.d("health.monthly_minimum"),
        "skladka_zdrowotna_ryczalt_do_60000_zl_miesiecznie": ryczalt_low,
        "uwagi": notes,
        "parametry": r.parameters(),
        "zrodla": r.sources(),
    }
