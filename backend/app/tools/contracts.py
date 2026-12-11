"""Umowa zlecenie and umowa o dzieło: contractor-side deductions for a single payment (gross → net)."""

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from app.tools.rules import get_rules, money, zloty


class ZlecenieInput(BaseModel):
    """Wynagrodzenie z umowy zlecenia: składki, podatek, kwota netto (jedna wypłata)."""

    model_config = ConfigDict(extra="forbid")  # a misspelled argument must fail, not be ignored

    year: int = Field(2026, description="Rok podatkowy")
    gross: Decimal = Field(..., gt=0, description="Kwota brutto z umowy w zł")
    age_under_26: bool = Field(
        False, description="Czy zleceniobiorca nie ukończył 26 lat (ulga dla młodych w PIT)"
    )
    student_under_26: bool = Field(
        False, description="Czy jest uczniem/studentem do 26 lat (zwolnienie z ZUS i NFZ)"
    )
    other_title_min_wage: bool = Field(
        False,
        description="Czy ma inny tytuł do ubezpieczeń (np. etat u innego pracodawcy) z podstawą ≥ minimalne "
        "wynagrodzenie — wtedy ze zlecenia płaci tylko składkę zdrowotną",
    )
    sickness_insurance: bool = Field(
        False, description="Czy przystąpił do dobrowolnego ubezpieczenia chorobowego"
    )
    youth_relief_used: Decimal = Field(
        Decimal(0),
        ge=0,
        description="Kwota przychodów objętych ulgą dla młodych wykorzystana wcześniej w roku",
    )


class DzieloInput(BaseModel):
    """Wynagrodzenie z umowy o dzieło: koszty (20% / 50% autorskie), podatek, kwota netto (jedna wypłata)."""

    model_config = ConfigDict(extra="forbid")  # a misspelled argument must fail, not be ignored

    year: int = Field(2026, description="Rok podatkowy")
    gross: Decimal = Field(..., gt=0, description="Kwota brutto z umowy w zł")
    author_rights_share: Decimal = Field(
        Decimal(0),
        ge=0,
        le=1,
        description="Część wynagrodzenia za przeniesienie praw autorskich (0–1), objęta 50% kosztami",
    )
    author_costs_used: Decimal = Field(
        Decimal(0), ge=0, description="Autorskie koszty (50%) wykorzystane wcześniej w roku, w zł"
    )


def _small_contract(r, gross: Decimal) -> dict | None:
    """Art. 30 ust. 1 pkt 5a: contracts up to 200 zł with a non-employee → flat 12% of revenue, no costs."""
    if gross <= Decimal(
        str(r.raw("pit.small_contract.max_amount")["value"])
    ):  # record source only if applied
        r.d("pit.small_contract.max_amount")
        tax = zloty(gross * r.d("pit.small_contract.rate"))
        return {
            "podatek_zryczaltowany": tax,
            "uwaga": "Umowa do 200 zł: zryczałtowany podatek 12% przychodu "
            "(jeśli zawarta z osobą niebędącą pracownikiem płatnika).",
        }
    return None


def calc_umowa_zlecenie(inp: ZlecenieInput) -> dict:
    r = get_rules(inp.year)
    gross = money(inp.gross)
    notes = []

    social = {"emerytalna": Decimal(0), "rentowa": Decimal(0), "chorobowa": Decimal(0)}
    health_due = True
    if inp.student_under_26:
        health_due = False
        notes.append(
            "Uczeń/student do 26 lat: brak obowiązkowych składek ZUS i składki zdrowotnej ze zlecenia."
        )
    elif inp.other_title_min_wage:
        notes.append(
            "Zbieg tytułów: inny tytuł z podstawą ≥ minimalne wynagrodzenie, ze zlecenia tylko składka zdrowotna."
        )
    else:
        social["emerytalna"] = money(gross * r.d("zus.rates.pension_employee"))
        social["rentowa"] = money(gross * r.d("zus.rates.disability_employee"))
        if inp.sickness_insurance:
            social["chorobowa"] = money(gross * r.d("zus.rates.sickness"))
    social_total = sum(social.values())
    health = money((gross - social_total) * r.d("health.scale_rate")) if health_due else Decimal(0)

    # PIT
    youth_left = (
        max(r.d("pit.youth_relief_limit") - inp.youth_relief_used, Decimal(0))
        if inp.age_under_26
        else Decimal(0)
    )
    exempt = min(gross, youth_left)
    if exempt:
        notes.append("Ulga dla młodych: przychód zwolniony z PIT do limitu rocznego.")
    taxable_revenue = gross - exempt

    small = _small_contract(r, gross) if not exempt else None
    if small:
        kup = Decimal(0)
        tax = small["podatek_zryczaltowany"]
        notes.append(small["uwaga"])
    else:
        share = taxable_revenue / gross if gross else Decimal(0)
        kup = money((taxable_revenue - social_total * share) * r.d("pit.kup.standard_rate"))
        base = zloty(max(taxable_revenue - social_total * share - kup, Decimal(0)))
        tax = zloty(base * r.d("pit.advance_rate_personal_activity"))

    net = money(gross - social_total - health - tax)
    return {
        "rok": inp.year,
        "brutto": gross,
        "skladki_spoleczne": social,
        "skladki_spoleczne_razem": money(social_total),
        "skladka_zdrowotna": health,
        "przychod_zwolniony_ulga_dla_mlodych": money(exempt),
        "koszty_uzyskania_przychodu": kup,
        "zaliczka_na_pit": tax,
        "netto": net,
        "uwagi": notes
        + [
            "Zaliczka 12% bez kwoty zmniejszającej (chyba że złożono PIT-2); "
            "ostateczny podatek ustala się w zeznaniu rocznym."
        ],
        "parametry": r.parameters(),
        "zrodla": r.sources(),
    }


def calc_umowa_o_dzielo(inp: DzieloInput) -> dict:
    r = get_rules(inp.year)
    gross = money(inp.gross)
    notes = [
        "Umowa o dzieło (z podmiotem innym niż własny pracodawca): brak składek ZUS i zdrowotnej.",
        "Ulga dla młodych nie obejmuje umów o dzieło (art. 21 ust. 1 pkt 148 dotyczy zleceń).",
    ]

    small = _small_contract(r, gross)
    if small:
        kup, tax = Decimal(0), small["podatek_zryczaltowany"]
        notes.append(small["uwaga"])
    else:
        author_part = money(gross * inp.author_rights_share)
        author_left = max(r.d("pit.kup.author_annual_limit") - inp.author_costs_used, Decimal(0))
        author_kup = min(money(author_part * r.d("pit.kup.author_rate")), author_left)
        if author_part and author_kup < money(author_part * Decimal("0.5")):
            notes.append("Osiągnięto roczny limit kosztów autorskich (120 000 zł); nadwyżka bez 50% kosztów.")
        standard_kup = money((gross - author_part) * r.d("pit.kup.standard_rate"))
        kup = money(author_kup + standard_kup)
        base = zloty(max(gross - kup, Decimal(0)))
        tax = zloty(base * r.d("pit.advance_rate_personal_activity"))

    return {
        "rok": inp.year,
        "brutto": gross,
        "koszty_uzyskania_przychodu": kup,
        "zaliczka_na_pit": tax,
        "netto": money(gross - tax),
        "uwagi": notes,
        "parametry": r.parameters(),
        "zrodla": r.sources(),
    }
