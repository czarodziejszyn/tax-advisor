"""Social (ZUS) and health contributions of a JDG owner.

Annual model: the whole year in one ZUS stage, contributions summed per calendar month of the tax year.
Health contribution uses the annual-settlement logic: rate × annual income, but not less than the sum of
monthly minimums (January 2026 still uses the previous year's minimum).
"""

from decimal import Decimal
from enum import StrEnum

from app.tools.rules import Rules, money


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
