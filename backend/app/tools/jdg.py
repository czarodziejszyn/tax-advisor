"""JDG: compare skala, liniowy and ryczałt for a given annual revenue and costs."""

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.tools.rules import Rules, get_rules, money, zloty
from app.tools.zus import TaxForm, ZusStage, annual_health, monthly_social, social_base

ASSUMPTIONS = [
    "Rachunek roczny: cały rok w jednym etapie ZUS, równomierne przychody.",
    "Składki społeczne odliczane od dochodu/przychodu (nie zaliczane do kosztów).",
    "Brak innych źródeł dochodu, ulg (np. na dzieci) i wspólnego rozliczenia z małżonkiem.",
    "Składka zdrowotna wg rozliczenia rocznego; dla ryczałtu próg wg rocznego przychodu.",
]


class JdgInput(BaseModel):
    """Porównanie form opodatkowania JDG (skala, liniowy, ryczałt) w ujęciu rocznym."""

    model_config = ConfigDict(extra="forbid")  # a misspelled argument must fail, not be ignored

    year: int = Field(2026, description="Rok podatkowy")
    revenue: Decimal = Field(..., ge=0, description="Roczny przychód netto w zł")
    costs: Decimal = Field(
        Decimal(0), ge=0, description="Roczne koszty uzyskania przychodu w zł (bez składek ZUS)"
    )
    zus_stage: ZusStage = Field(
        ZusStage.PELNY, description="Etap ZUS: ulga_na_start, preferencyjny, maly_zus_plus, pelny"
    )
    sickness_insurance: bool = Field(True, description="Czy opłaca dobrowolne ubezpieczenie chorobowe")
    ryczalt_rate: Decimal | None = Field(
        None,
        gt=0,
        lt=1,
        description="Stawka ryczałtu jako ułamek, np. 0.12 dla usług IT; brak = pomiń ryczałt",
    )
    prior_year_income: Decimal | None = Field(
        None, ge=0, description="Dochód z poprzedniego roku (tylko Mały ZUS Plus)"
    )


def _social(r: Rules, inp: JdgInput) -> tuple[Decimal, dict[str, Decimal]]:
    base = social_base(r, inp.zus_stage, prior_year_income=inp.prior_year_income)
    monthly = monthly_social(r, base, sickness=inp.sickness_insurance)
    return base, monthly


def _scale_tax(r: Rules, base: Decimal) -> Decimal:
    base = zloty(max(base, Decimal(0)))
    threshold = r.d("pit.scale.threshold")
    low = r.d("pit.scale.rate_low")
    if base <= threshold:
        tax = base * low - r.d("pit.scale.tax_reducing_amount")
    else:
        tax = (
            threshold * low
            - r.d("pit.scale.tax_reducing_amount")
            + (base - threshold) * r.d("pit.scale.rate_high")
        )
    return zloty(max(tax, Decimal(0)))


def _solidarity(r: Rules, income: Decimal) -> Decimal:
    excess = income - r.d("pit.solidarity_levy.threshold")
    return zloty(excess * r.d("pit.solidarity_levy.rate")) if excess > 0 else Decimal(0)


def compare_jdg_tax_forms(inp: JdgInput) -> dict:
    r = get_rules(inp.year)
    zus_base, monthly = _social(r, inp)
    social = money(sum(monthly.values()) * 12)
    income = inp.revenue - inp.costs  # dochód przed odliczeniem składek
    income_after_social = income - social

    results = {}

    # Skala: health 9% of income, not deductible.
    health = annual_health(r, TaxForm.SKALA, income=income_after_social)
    tax = _scale_tax(r, income_after_social)
    levy = _solidarity(r, income_after_social)
    results["skala"] = {
        "podstawa_opodatkowania": zloty(max(income_after_social, 0)),
        "podatek": tax,
        "skladka_zdrowotna": health,
        "danina_solidarnosciowa": levy,
    }

    # Liniowy: health 4.9%, deductible up to the annual limit.
    health = annual_health(r, TaxForm.LINIOWY, income=income_after_social)
    deductible = min(health, r.d("pit.linear_health_deduction_limit"))
    base = zloty(max(income_after_social - deductible, Decimal(0)))
    tax = zloty(base * r.d("pit.linear_rate"))
    levy = _solidarity(r, income_after_social)
    results["liniowy"] = {
        "podstawa_opodatkowania": base,
        "podatek": tax,
        "skladka_zdrowotna": health,
        "odliczona_skladka_zdrowotna": deductible,
        "danina_solidarnosciowa": levy,
    }

    # Ryczałt: tax on revenue (costs ignored), health by revenue bracket, 50% of health deductible.
    if inp.ryczalt_rate is not None:
        revenue_after_social = inp.revenue - social
        health = annual_health(r, TaxForm.RYCZALT, income=Decimal(0), ryczalt_revenue=revenue_after_social)
        deductible = money(health * r.d("ryczalt.health_deduction_share"))
        base = zloty(max(revenue_after_social - deductible, Decimal(0)))
        tax = zloty(base * inp.ryczalt_rate)
        results["ryczalt"] = {
            "stawka": inp.ryczalt_rate,
            "podstawa_opodatkowania": base,
            "podatek": tax,
            "skladka_zdrowotna": health,
            "odliczona_skladka_zdrowotna": deductible,
            "danina_solidarnosciowa": Decimal(0),
        }

    for res in results.values():
        burden = res["podatek"] + res["skladka_zdrowotna"] + res["danina_solidarnosciowa"] + social
        res["skladki_spoleczne"] = social
        res["obciazenia_razem"] = money(burden)
        res["na_reke_rocznie"] = money(inp.revenue - inp.costs - burden)
        res["na_reke_miesiecznie"] = money(res["na_reke_rocznie"] / 12)

    best = max(results, key=lambda k: results[k]["na_reke_rocznie"])
    # Ready-made differences, so the assistant never has to subtract numbers itself.
    for res in results.values():
        diff = results[best]["na_reke_rocznie"] - res["na_reke_rocznie"]
        res["strata_wobec_najkorzystniejszej_rocznie"] = money(diff)
        res["strata_wobec_najkorzystniejszej_miesiecznie"] = money(diff / 12)
    return {
        "rok": inp.year,
        "przychod": money(inp.revenue),
        "koszty": money(inp.costs),
        "zus": {
            "etap": inp.zus_stage.value,
            "podstawa_miesieczna": zus_base,
            "skladki_miesiecznie": monthly,
            "skladki_spoleczne_rocznie": social,
        },
        "formy": results,
        "najkorzystniejsza": best,
        "zalozenia": ASSUMPTIONS,
        "parametry": r.parameters(),
        "zrodla": r.sources(),
    }
