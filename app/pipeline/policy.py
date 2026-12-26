"""Политика HITL: чистая функция, без БД и сети. Порядок проверок важен, первое совпадение побеждает.
Пороги и списки в MVP в коде, позже переедут в config_versions."""

from dataclasses import dataclass
import re

from .contract import AgentResponse

POLICY_VERSION = "policy-v6"

AUTO_MIN_CONFIDENCE = 0.85
CLARIFY_MIN_CONFIDENCE = 0.5
GROUNDING_MIN = 0.7
LARGE_AMOUNT_RUB = 100_000

AUTO_SUBCATEGORIES = frozenset({"deposit_rate", "card_status", "app_login_help", "transfer_status"})
KB_AUTO_SUBCATEGORIES = frozenset({
    "deposit_rates", "loan_rates", "loan_payment_schedule", "account_statement", "credit_card_grace_period",
    "virtual_card", "digital_channels", "support_channels",
    "app_launch_failure", "sms_login_code", "login_error_outage",
    "transfer_security_limits", "card_delivery", "card_reissue", "deposit_insurance",
})
_KB_SOURCE = re.compile(r"source/knowledge#L[1-9]\d*(?:-L[1-9]\d*)?")
ESCALATE_CATEGORIES = frozenset({"fraud", "complaint", "threat", "legal"})
FINANCIAL_SUBCATEGORIES = frozenset({"refund", "card_block", "limit_change", "product_change", "personal_data_change"})
PRIVATE_SEGMENTS = frozenset({"private"})

AGENT_ERROR_RULES = {
    "unavailable": "agent_unavailable",
    "invalid": "agent_invalid",
    "exhausted": "retry_exhausted",
}


@dataclass(frozen=True)
class Decision:
    branch: str  # auto | clarify | l2 | escalated
    rule: str
    priority: str
    reason: str | None = None


def _at_least_high(priority: str) -> str:
    return priority if priority in ("high", "critical") else "high"


def _uncertain(rule: str, agent: AgentResponse, repeat_clarify: bool) -> Decision:
    # Уточняем один раз; если клиент уже отвечал на уточнение и ситуация не прояснилась, передаём человеку
    if repeat_clarify:
        return Decision("l2", "clarify_exhausted", agent.priority)
    return Decision("clarify", rule, agent.priority)


def decide(
    agent: AgentResponse | None,
    agent_error: str | None,
    segment: str | None,
    repeat_clarify: bool,
    *,
    demo_source: str | None = None,
) -> Decision:
    if agent is None:
        rule = AGENT_ERROR_RULES.get(agent_error or "", "agent_unavailable")
        return Decision("escalated", rule, "normal", reason=rule)

    if agent.safety_flags:
        return Decision("escalated", "safety_flag", "critical", reason="safety_flag")

    if agent.category in ESCALATE_CATEGORIES:
        priority = "critical" if agent.category == "fraud" else "high"
        return Decision("escalated", "sensitive_topic", priority, reason=agent.category)

    if agent.complexity == "escalation":
        reason = agent.routing.reason if agent.routing else "complexity_escalation"
        return Decision("escalated", "agent_complexity", _at_least_high(agent.priority), reason=reason)

    if agent.routing is not None:
        routing = agent.routing
        if routing.first_queue == "HITL":
            return Decision("escalated", "agent_hitl", _at_least_high(agent.priority), reason=routing.reason)
        if agent.subcategory in FINANCIAL_SUBCATEGORIES:
            return Decision("l2", "financial_action", _at_least_high(agent.priority))
        if (routing.first_queue == "L1" and agent.needs_clarification and agent.clarify_question
                and not routing.requires_hitl_review and segment not in PRIVATE_SEGMENTS
                and agent.supervisor and agent.supervisor.status == "CLARIFY"
                and (agent.supervisor.strategy != "ensemble" or (
                    {v.validator for v in agent.supervisor.validations}
                    == {"grounding", "math", "completeness", "context", "quality", "policy"}
                    and all(v.status != "fail" for v in agent.supervisor.validations)))):
            return Decision("clarify", "l1_clarification", agent.priority)
        if routing.requires_hitl_review or routing.first_queue == "L2":
            if agent.needs_clarification and agent.clarify_question and not routing.requires_hitl_review:
                return _uncertain("uncertain", agent, repeat_clarify)
            return Decision("l2", "agent_l2", agent.priority, reason=routing.reason)
        verified_plan = (routing.verified_plan and agent.supervisor is not None
                         and agent.supervisor.status == "PASS"
                         and set(agent.intents) == set(agent.supervisor.intents)
                         and {v.validator for v in agent.supervisor.validations}
                         == {"grounding", "math", "completeness", "context", "quality", "policy"}
                         and len(agent.supervisor.validations) == 6
                         and all(v.status == "pass" or (v.validator == "math" and v.status == "not_applicable"
                                                        and not agent.supervisor.calculations)
                                 for v in agent.supervisor.validations))
        if (segment in PRIVATE_SEGMENTS or agent.needs_clarification or agent.tone == "negative"
                or ((agent.complexity != "simple" or len(agent.intents) != 1) and not verified_plan)):
            return Decision("l2", "agent_l1_requires_operator", agent.priority)
        if (routing.answer_origin == "calculator" and verified_plan and agent.supervisor.calculations
                and agent.supervisor.classified_type == "final_answer" and agent.confidence >= AUTO_MIN_CONFIDENCE
                and agent.reply and not agent.reply.sources and agent.reply.grounding >= GROUNDING_MIN):
            return Decision("auto", "verified_calculator_answer", agent.priority)
        public_knowledge = routing.answer_origin == "public_knowledge"
        if (demo_source and re.fullmatch(r"synthetic_bank\.products#SYN-(?:statement_account|card_order|loan)-\d+", demo_source)
                and agent.subcategory in KB_AUTO_SUBCATEGORIES and agent.confidence >= AUTO_MIN_CONFIDENCE
                and agent.reply and agent.reply.sources == [demo_source] and agent.reply.grounding >= GROUNDING_MIN):
            return Decision("auto", "grounded_demo_product", agent.priority)
        if agent.supervisor is not None and agent.supervisor.status != "PASS":
            return Decision("l2", "supervisor_not_passed", agent.priority)
        if ((public_knowledge or agent.subcategory in KB_AUTO_SUBCATEGORIES) and agent.confidence >= AUTO_MIN_CONFIDENCE
                and agent.reply and agent.reply.sources and agent.reply.grounding >= GROUNDING_MIN
                and all(_KB_SOURCE.fullmatch(source) for source in agent.reply.sources)):
            return Decision("auto", "grounded_public_knowledge" if public_knowledge else "grounded_kb_answer", agent.priority)
        return Decision("l2", "agent_l1_without_grounded_reply", agent.priority)

    if agent.subcategory in FINANCIAL_SUBCATEGORIES:
        return Decision("l2", "financial_action", _at_least_high(agent.priority))

    amount = agent.entities.get("amount_rub")
    if segment in PRIVATE_SEGMENTS and isinstance(amount, (int, float)) and amount >= LARGE_AMOUNT_RUB:
        return Decision("l2", "large_amount_private", _at_least_high(agent.priority))

    if len(agent.intents) > 1:
        return Decision("l2", "multi_intent", agent.priority)

    if agent.tone == "negative":
        return Decision("l2", "negative_tone", agent.priority)

    if agent.confidence < CLARIFY_MIN_CONFIDENCE:
        return _uncertain("low_confidence", agent, repeat_clarify)

    if agent.needs_clarification or agent.confidence < AUTO_MIN_CONFIDENCE:
        return _uncertain("uncertain", agent, repeat_clarify)

    grounded = agent.reply is not None and bool(agent.reply.sources) and agent.reply.grounding >= GROUNDING_MIN
    if not grounded:
        return _uncertain("weak_grounding", agent, repeat_clarify)

    if agent.subcategory not in AUTO_SUBCATEGORIES:
        return Decision("l2", "not_in_allow_list", agent.priority)

    return Decision("auto", "auto_allowed", agent.priority)
