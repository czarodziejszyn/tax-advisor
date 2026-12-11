from app.guardrails.numbers import check_numbers, parse_number


def test_parse_polish_number_formats():
    assert parse_number("12 900") == 12900
    assert parse_number("1 926,76") == parse_number("1926.76")
    assert parse_number("240", "k") == 240000
    assert parse_number("1,5", "mln") == 1500000


def test_grounded_in_tool_results_with_rounding_and_rate_fractions():
    tool = [{"formy": {"liniowy": {"podatek": "35574", "na_reke_rocznie": "151657.81"}}, "stawka": "0.12"}]
    ans = "Podatek liniowy wyniesie 35 574 zł, na rękę ok. 151 658 zł rocznie. Ryczałt 12 % [2]."
    res = check_numbers(ans, texts=[], tool_results=tool)
    assert res.passed and res.checked == 3


def test_grounded_in_sources_and_question():
    res = check_numbers(
        "Przy przychodzie 240 tys. zł stawka wynosi 19 % [1], a limit to 14 100 zł.",
        texts=["Mam 240k przychodu", "wynosi 19 % podstawy obliczenia podatku", "nie więcej niż 14 100 zł"],
        tool_results=[],
    )
    assert res.passed, res.ungrounded


def test_flags_invented_numbers():
    res = check_numbers(
        "Zapłacisz 12 345 zł podatku i 9 % składki.",
        texts=["stawka 19 %"],
        tool_results=[{"podatek": "35574"}],
    )
    assert not res.passed
    assert res.ungrounded == ["12 345 zł", "9 %"]


def test_article_numbers_are_not_checked():
    assert check_numbers("Zgodnie z art. 30c ust. 2 pkt 1 [3].", texts=[], tool_results=[]).checked == 0


def test_numbers_in_legal_references_do_not_ground_values():
    res = check_numbers("Składka wynosi 9 %.", texts=["zgodnie z art. 22 ust. 9 pkt 3"], tool_results=[])
    assert not res.passed
