import pytest

from agent.calculator import call_tool, ParameterError
from agent.dialogue import semantic_calculation_plan
from agent.validators import validate_math


@pytest.mark.parametrize("rate,timing,expected", [
    ("14", "end", "22510.97"),
    ("0", "end", "27777.78"),
    ("0", "start", "27777.78"),
])
def test_target_accumulation(rate, timing, expected):
    facts = [{"name": "целевая сумма", "role": "target_amount", "value": "1000000", "unit": "RUB", "message_index": 0},
             {"name": "срок", "role": "horizon_months", "value": "3", "unit": "years", "message_index": 0}]
    args = {"target_amount": "1000000", "annual_rate": rate, "horizon_months": "36",
            "contribution_timing": timing,
            "argument_sources": {"target_amount": ["fact:0"], "annual_rate": ["scenario"],
                                 "horizon_months": ["fact:1"], "contribution_timing": ["scenario"]}}
    plan = semantic_calculation_plan("calculate_monthly_contribution", args, facts, [])
    result = call_tool(plan.tool, plan.parameters, plan.sources)
    assert result.result["monthly_contribution"] == expected
    assert validate_math(plan, result).status == "pass"
    wrong = {"principal": "1000000", "annual_rate": rate, "horizon_months": "36", "cycle_months": "12",
             "argument_sources": {"principal": ["fact:0"], "annual_rate": ["scenario"],
                                  "horizon_months": ["fact:1"], "cycle_months": ["scenario"]}}
    with pytest.raises(ParameterError):
        semantic_calculation_plan("calculate_reinvestment", wrong, facts, [])


def test_model_name_aliases_without_role():
    facts = [{"name": "target_amount", "value": "600000", "unit": "RUB", "message_index": 0},
             {"name": "срок накопления", "value": "3", "unit": "years", "message_index": 0},
             {"name": "отсутствие начального капитала", "value": "0", "unit": "RUB", "message_index": 1}]
    args = {"target_amount": "600000", "annual_rate": "14", "horizon_months": "36", "initial_balance": "0",
            "argument_sources": {"target_amount": ["fact:0"], "annual_rate": ["scenario"],
                                 "horizon_months": ["fact:1"], "initial_balance": ["fact:2"]}}
    plan = semantic_calculation_plan("calculate_monthly_contribution", args, facts, [])
    result = call_tool(plan.tool, plan.parameters, plan.sources)
    assert result.result["monthly_contribution"] == "13506.58"
    assert validate_math(plan, result).status == "pass"


@pytest.mark.parametrize("mapping", [None, {"target_amount": "fact:0"},
                                    {"target_amount": ["fact:0"], "initial_balance": []}])
def test_missing_references_recovered_from_unique_typed_facts(mapping):
    facts = [{"name": "target_amount", "value": "600000", "unit": "RUB", "message_index": 0},
             {"name": "срок накопления", "value": "3", "unit": "years", "message_index": 3},
             {"name": "отсутствие начального капитала", "value": "0", "unit": "RUB", "message_index": 2},
             {"name": "условная ставка", "value": "14", "unit": "percent", "message_index": 3}]
    args = {"target_amount": "600000", "annual_rate": "14", "horizon_months": "36",
            "initial_balance": "0", "contribution_timing": "end"}
    if mapping is not None:
        args["argument_sources"] = mapping
    plan = semantic_calculation_plan("calculate_monthly_contribution", args, facts, [])
    result = call_tool(plan.tool, plan.parameters, plan.sources)
    assert result.result["monthly_contribution"] == "13506.58"
    assert plan.sources["target_amount"] == ["client_input:0"]
    assert plan.sources["annual_rate"] == ["client_input:3"]
    assert plan.sources["contribution_timing"] == ["scenario_assumption"]
    with pytest.raises(ParameterError, match="annual_rate"):
        semantic_calculation_plan("calculate_monthly_contribution", {**args, "annual_rate": "15"}, facts, [])


@pytest.mark.parametrize("status,bank_rate,has_call,answer,expected", [
    ("calculation_only", False, True, "При условной ставке взнос 19 892,88 ₽.", "L1"),
    ("calculation_only", False, True, "При условной ставке взнос 19 000 ₽.", "L2"),
    ("calculation_only", True, True, "По тарифу банка взнос 19 892,88 ₽.", "L2"),
    ("supported", False, True, "Банк гарантирует 12%. Взнос 19 892,88 ₽.", "L2"),
    ("calculation_only", False, False, "При условной ставке взнос 19 892,88 ₽.", "L2"),
])
def test_calculation_grounding(status, bank_rate, has_call, answer, expected):
    from agent.calculation_plan import CalculationPlan
    from agent.validators import route_review

    params = {"initial_balance": "100000", "target_amount": "1000000", "horizon_months": "36",
              "annual_rate": "12", "contribution_timing": "end"}
    refs = ("source/knowledge#L157-L161",) if bank_rate else ()
    sources = {key: ["client_input:0"] for key in params}
    if bank_rate:
        sources["annual_rate"] = list(refs)
    plan = CalculationPlan("calculate_monthly_contribution", params, sources, refs)
    audit = {"route": "L1", "grounding_status": status, "classified_type": "final_answer",
             "context_status": "consistent", "passage_ids": []}
    calls = [(plan, plan.execute())] if has_call else []
    assert route_review(audit, answer, [], calls, question="Каков взнос при условной ставке?")[0] == expected
