from app.pipeline.contract import AgentResponse
from app.pipeline.policy import decide

BASE = dict(
    category="cards", subcategory="card_status", complexity="simple", priority="normal",
    intents=["card_status"], confidence=0.93, tone="neutral", safety_flags=[], entities={},
    summary="", needs_clarification=False,
    reply={"text": "ok", "sources": ["cards_v1"], "grounding": 0.9},
    versions={"model": "m", "prompt": "p", "taxonomy": "t"},
)


def make(**kw) -> AgentResponse:
    data = {**BASE, **kw}
    return AgentResponse.model_validate(data)


def test_auto_when_confident_and_grounded():
    d = decide(make(), None, "mass", False)
    assert (d.branch, d.rule) == ("auto", "auto_allowed")


def test_fraud_escalates_critical():
    d = decide(make(category="fraud", complexity="escalation", priority="critical"), None, "mass", False)
    assert (d.branch, d.priority) == ("escalated", "critical")


def test_safety_flag_wins_over_everything():
    d = decide(make(safety_flags=["injection"]), None, "mass", False)
    assert d.rule == "safety_flag"


def test_financial_action_goes_to_l2():
    d = decide(make(subcategory="refund", category="cards"), None, "mass", False)
    assert (d.branch, d.rule) == ("l2", "financial_action")


def test_low_confidence_first_time_clarifies():
    d = decide(make(confidence=0.3, needs_clarification=True), None, "mass", False)
    assert d.branch == "clarify"


def test_low_confidence_after_clarify_goes_to_l2():
    d = decide(make(confidence=0.3, needs_clarification=True), None, "mass", True)
    assert (d.branch, d.rule) == ("l2", "clarify_exhausted")


def test_multi_intent_goes_to_l2():
    d = decide(make(intents=["refund", "tariff_change"]), None, "mass", False)
    assert d.rule == "multi_intent"


def test_negative_tone_goes_to_l2():
    d = decide(make(tone="negative"), None, "mass", False)
    assert d.rule == "negative_tone"


def test_private_large_amount_goes_to_l2():
    d = decide(make(entities={"amount_rub": 250_000}), None, "private", False)
    assert d.rule == "large_amount_private"


def test_no_grounding_means_no_auto():
    d = decide(make(reply={"text": "ok", "sources": [], "grounding": 0.9}), None, "mass", False)
    assert d.branch == "clarify"


def test_agent_unavailable_escalates():
    d = decide(None, "unavailable", None, False)
    assert (d.branch, d.rule) == ("escalated", "agent_unavailable")


def test_retry_exhausted_escalates():
    d = decide(None, "exhausted", None, False)
    assert d.rule == "retry_exhausted"


def test_complexity_escalation_never_low_priority():
    d = decide(make(complexity="escalation", priority="low", reply=None), None, "mass", False)
    assert d.branch == "escalated" and d.priority in ("high", "critical")
