"""Calculator tests. Expected values were computed by hand from the 2026 parameters in rules/2026.yaml
(and, for ZUS, match the amounts published for 2026: 1926.76 zł full / 1788.29 zł without sickness)."""

from decimal import Decimal as D

import pytest

from app.tools.contracts import DzieloInput, ZlecenieInput, calc_umowa_o_dzielo, calc_umowa_zlecenie
from app.tools.jdg import JdgInput, compare_jdg_tax_forms
from app.tools.rules import UnsupportedYear, get_rules
from app.tools.vat import VatInput, vat_exemption_check
from app.tools.zus import TaxForm, ZusStage, annual_health, monthly_social, social_base


@pytest.fixture
def r():
    return get_rules(2026)


def test_full_zus_matches_published_amounts(r):
    base = social_base(r, ZusStage.PELNY)
    assert base == D("5652.00")
    m = monthly_social(r, base, sickness=True)
    assert m == {
        "emerytalna": D("1103.27"),
        "rentowa": D("452.16"),
        "chorobowa": D("138.47"),
        "wypadkowa": D("94.39"),
        "fundusz_pracy": D("138.47"),
    }
    assert sum(m.values()) == D("1926.76")
    assert sum(monthly_social(r, base, sickness=False).values()) == D("1788.29")


def test_preferential_zus_has_no_labour_fund(r):
    base = social_base(r, ZusStage.PREFERENCYJNY)
    assert base == D("1441.80")
    m = monthly_social(r, base, sickness=True)
    assert m["fundusz_pracy"] == 0
    assert sum(m.values()) == D("456.18")  # 281.44 + 115.34 + 35.32 + 24.08


def test_ulga_na_start_and_maly_zus_plus_bounds(r):
    assert social_base(r, ZusStage.ULGA_NA_START) == 0
    assert social_base(r, ZusStage.MALY_ZUS_PLUS, prior_year_income=D(10000)) == D("1441.80")  # floor
    assert social_base(r, ZusStage.MALY_ZUS_PLUS, prior_year_income=D(500000)) == D("5652.00")  # cap
    assert social_base(r, ZusStage.MALY_ZUS_PLUS, prior_year_income=D(73000)) == D("3000.00")
    with pytest.raises(ValueError):
        social_base(r, ZusStage.MALY_ZUS_PLUS)


def test_health_minimum_and_ryczalt_brackets(r):
    assert annual_health(r, TaxForm.SKALA, income=D(1000)) == D("5072.90")  # 314.96 + 11 × 432.54
    assert annual_health(r, TaxForm.RYCZALT, income=D(0), ryczalt_revenue=D(50000)) == D(
        "5980.20"
    )  # 498.35×12
    assert annual_health(r, TaxForm.RYCZALT, income=D(0), ryczalt_revenue=D(200000)) == D(
        "9966.96"
    )  # 830.58×12
    assert annual_health(r, TaxForm.RYCZALT, income=D(0), ryczalt_revenue=D(400000)) == D(
        "17940.48"
    )  # 1495.04×12


def test_compare_forms_it_contractor():
    res = compare_jdg_tax_forms(JdgInput(revenue=D(240000), costs=D(20000), ryczalt_rate=D("0.12")))
    f = res["formy"]
    assert res["zus"]["skladki_spoleczne_rocznie"] == D("23121.12")
    # skala: 196 879 → 10 800 + 32% × 76 879
    assert (f["skala"]["podatek"], f["skala"]["skladka_zdrowotna"]) == (D(35401), D("17719.10"))
    # liniowy: health 4.9% deductible (below 14 100 limit); 19% × 187 232
    assert (f["liniowy"]["podatek"], f["liniowy"]["skladka_zdrowotna"]) == (D(35574), D("9647.07"))
    # ryczałt 12%: (240 000 − 23 121.12 − 4 983.48) × 12%
    assert (f["ryczalt"]["podatek"], f["ryczalt"]["skladka_zdrowotna"]) == (D(25427), D("9966.96"))
    assert res["najkorzystniejsza"] == "ryczalt"
    assert f["liniowy"]["na_reke_rocznie"] == D("151657.81")
    assert "art. 30c ust. 1 ustawy o PIT" in res["zrodla"]


def test_linear_health_deduction_is_capped():
    res = compare_jdg_tax_forms(JdgInput(revenue=D(600000), costs=D(0)))
    lin = res["formy"]["liniowy"]
    assert lin["skladka_zdrowotna"] > D(14100)
    assert lin["odliczona_skladka_zdrowotna"] == D(14100)


def test_low_income_skala_tax_floor_at_zero():
    res = compare_jdg_tax_forms(JdgInput(revenue=D(30000), costs=D(10000), zus_stage=ZusStage.ULGA_NA_START))
    assert res["formy"]["skala"]["podatek"] == 0  # 20 000 × 12% − 3 600 < 0


def test_zlecenie_standard():
    res = calc_umowa_zlecenie(ZlecenieInput(gross=D(5000)))
    assert res["skladki_spoleczne_razem"] == D("563.00")
    assert res["skladka_zdrowotna"] == D("399.33")
    assert res["koszty_uzyskania_przychodu"] == D("887.40")
    assert res["zaliczka_na_pit"] == D(426)
    assert res["netto"] == D("3611.67")


def test_zlecenie_student_and_youth_relief():
    res = calc_umowa_zlecenie(ZlecenieInput(gross=D(4000), student_under_26=True, age_under_26=True))
    assert res["skladki_spoleczne_razem"] == 0 and res["skladka_zdrowotna"] == 0
    assert res["zaliczka_na_pit"] == 0 and res["netto"] == D("4000.00")


def test_zlecenie_youth_relief_limit_partially_used():
    res = calc_umowa_zlecenie(ZlecenieInput(gross=D(5000), age_under_26=True, youth_relief_used=D(84528)))
    assert res["przychod_zwolniony_ulga_dla_mlodych"] == D("1000.00")
    assert res["zaliczka_na_pit"] > 0


def test_zlecenie_other_title_only_health_and_small_contract():
    res = calc_umowa_zlecenie(ZlecenieInput(gross=D(1000), other_title_min_wage=True))
    assert res["skladki_spoleczne_razem"] == 0 and res["skladka_zdrowotna"] == D("90.00")
    small = calc_umowa_zlecenie(ZlecenieInput(gross=D(150), other_title_min_wage=True))
    assert small["zaliczka_na_pit"] == D(18)  # 12% × 150, art. 30 ust. 1 pkt 5a


def test_dzielo_author_costs_and_limit():
    assert calc_umowa_o_dzielo(DzieloInput(gross=D(5000)))["zaliczka_na_pit"] == D(480)  # (5000−1000)×12%
    full = calc_umowa_o_dzielo(DzieloInput(gross=D(5000), author_rights_share=D(1)))
    assert (full["koszty_uzyskania_przychodu"], full["zaliczka_na_pit"], full["netto"]) == (
        D(2500),
        D(300),
        D(4700),
    )
    capped = calc_umowa_o_dzielo(
        DzieloInput(gross=D(10000), author_rights_share=D(1), author_costs_used=D(119000))
    )
    assert capped["koszty_uzyskania_przychodu"] == D(1000)


def test_vat_limit_prorated_and_exceeded():
    res = vat_exemption_check(VatInput(sales_so_far=D(50000), business_start="2026-07-01"))
    assert res["limit"] == D("120986.30")  # 240 000 × 184/365
    assert res["zwolnienie_mozliwe"]
    over = vat_exemption_check(VatInput(sales_so_far=D(250000)))
    assert not over["zwolnienie_mozliwe"]
    assert not vat_exemption_check(VatInput(excluded_activity=True))["zwolnienie_mozliwe"]


def test_unsupported_year():
    with pytest.raises(UnsupportedYear):
        get_rules(2019)


def test_zus_tool_without_revenue():
    from app.tools.zus import ZusInput, calc_zus_jdg

    res = calc_zus_jdg(ZusInput())
    assert res["skladki_spoleczne_razem_miesiecznie"] == D("1926.76")
    assert res["minimalna_skladka_zdrowotna_miesiecznie"] == D("432.54")
    assert res["skladka_zdrowotna_ryczalt_do_60000_zl_miesiecznie"] == D("498.35")
    start = calc_zus_jdg(ZusInput(zus_stage=ZusStage.ULGA_NA_START))
    assert start["skladki_spoleczne_razem_miesiecznie"] == 0


def test_compare_forms_reports_differences():
    res = compare_jdg_tax_forms(JdgInput(revenue=D(240000), costs=D(20000), ryczalt_rate=D("0.12")))
    f = res["formy"]
    assert f["ryczalt"]["strata_wobec_najkorzystniejszej_rocznie"] == 0
    assert f["liniowy"]["strata_wobec_najkorzystniejszej_rocznie"] == D("9827.11")  # 161 484.92 − 151 657.81
    assert f["liniowy"]["strata_wobec_najkorzystniejszej_miesiecznie"] == D("818.93")
