import json

from app.tools.registry import TOOLS, llm_tools, run_tool


def test_schemas_use_only_simple_types():
    def walk(node):
        assert "anyOf" not in node and "$ref" not in node
        for v in node.get("properties", {}).values():
            assert v["type"] in ("string", "number", "integer", "boolean")
            walk(v)

    tools = llm_tools()
    assert {t["function"]["name"] for t in tools} == set(TOOLS)
    for t in tools:
        walk(t["function"]["parameters"])
    jdg = next(t for t in tools if t["function"]["name"] == "compare_jdg_tax_forms")["function"]["parameters"]
    assert jdg["required"] == ["revenue"]
    assert jdg["properties"]["zus_stage"]["enum"] == [
        "ulga_na_start",
        "preferencyjny",
        "maly_zus_plus",
        "pelny",
    ]


def test_run_tool_accepts_json_string_and_returns_jsonable():
    res = run_tool("calc_umowa_o_dzielo", json.dumps({"gross": 5000}))
    json.dumps(res)
    assert res["zaliczka_na_pit"] == "480"


def test_run_tool_errors_are_returned_not_raised():
    assert "error" in run_tool("nope", {})
    assert run_tool("compare_jdg_tax_forms", {"revenue": -5})["error"] == "Nieprawidłowe parametry"
    assert "Brak parametrów" in run_tool("compare_jdg_tax_forms", {"revenue": 1, "year": 2019})["error"]


def test_misspelled_argument_is_rejected():
    # observed with gpt-oss-120b: "rycalt_rate" instead of "ryczalt_rate" silently dropped the ryczałt comparison
    res = run_tool("compare_jdg_tax_forms", {"revenue": 240000, "rycalt_rate": 0.12})
    assert res["error"] == "Nieprawidłowe parametry"
    assert res["details"][0]["loc"] == ["rycalt_rate"]
