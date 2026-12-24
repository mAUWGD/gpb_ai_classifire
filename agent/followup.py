"""Classify a customer's answer to an agent's clarification using the full conversation."""

from agent.deepseek import DeepSeekGateway, FollowupClassification
from agent.entities import extract_entities
from agent.generation import answer_from_public_knowledge, draft_for_operator, eligible_public_question
from agent.retrieval import load_knowledge_index
from app.pipeline.contract import AgentRequest, AgentResponse, RoutingAdvice, Usage, Versions
from routing.clean import clean_text
from routing.knowledge_taxonomy import TOPICS_BY_ID
from routing.main import assess_safety
from routing.routing_policy import (
    KNOWLEDGE_RISKS, depends_on_attachment, is_complaint_guidance,
    is_direct_financial_command, is_fraud_prevention_question, is_topic_operation, text_risk,
)


def _mandatory_review(text: str, classification: FollowupClassification | None) -> str | None:
    topic = classification.subcategory if classification else None
    question = classification.resolved_question if classification else text
    risk = text_risk(text) or text_risk(question)
    if risk:
        return risk
    if depends_on_attachment(text) or depends_on_attachment(question):
        return "attachment_requires_review"
    if classification and classification.risk_reason:
        return classification.risk_reason
    topic_risk = KNOWLEDGE_RISKS.get(topic)
    if topic_risk and not (topic_risk == "suspected_fraud" and is_fraud_prevention_question(question)):
        return topic_risk
    if topic == "service_complaint" and not is_complaint_guidance(question):
        return "complaint_requires_review"
    if (classification and classification.operation_intent == "execute"
            or is_direct_financial_command(text) or is_direct_financial_command(question)
            or is_topic_operation(text, topic) or is_topic_operation(question, topic)):
        return "financial_or_irreversible_action"
    return None


def process_followup(body: AgentRequest, gateway: DeepSeekGateway | None, versions: Versions) -> AgentResponse:
    text = clean_text(body.text, collapse_repeats=False)
    safety = assess_safety(text)
    classification = None
    usage = Usage()
    reply = None
    reason = "llm_followup_unavailable"
    queue = "L2"

    if safety["is_blocked"]:
        queue, reason = "HITL", safety["block_reason"] or "safety_check_failed"
    else:
        if gateway is not None:
            classification, usage = gateway.classify_followup(body)

        risk = _mandatory_review(text, classification)
        if risk:
            queue, reason = "HITL", risk
        elif classification is not None:
            queue = classification.first_queue
            reason = "llm_followup_hitl" if queue == "HITL" else "llm_followup_specialist"
            if queue == "L1":
                topic = TOPICS_BY_ID.get(classification.subcategory)
                question = classification.resolved_question
                if (topic is not None and classification.operation_intent in {"other", "procedure"}
                        and not body.attachments_meta and not (body.client and body.client.segment == "private")
                        and eligible_public_question(question, topic.id)):
                    passages = load_knowledge_index().search_public(question, topic.sections, answer_topic=topic.id)
                    reply, answer_usage = answer_from_public_knowledge(
                        question, passages, gateway, context=body,
                    )
                    usage = Usage(
                        tokens_in=usage.tokens_in + answer_usage.tokens_in,
                        tokens_out=usage.tokens_out + answer_usage.tokens_out,
                        cost_usd=usage.cost_usd + answer_usage.cost_usd,
                    )
                if reply is not None:
                    reason = "llm_followup_public_knowledge"
                else:
                    queue, reason = "L2", "llm_followup_without_grounded_reply"

    topic = TOPICS_BY_ID.get(classification.subcategory) if classification else None
    subcategory = topic.id if topic else "other"
    operation_intent = classification.operation_intent if classification else None
    safety_flags = [reason] if safety["is_blocked"] else []
    return AgentResponse(
        category=topic.category if topic else "other",
        subcategory=subcategory,
        complexity={"L1": "simple", "L2": "complex", "HITL": "escalation"}[queue],
        priority="critical" if safety_flags or reason == "suspected_fraud" else "high" if queue == "HITL" else "normal",
        intents=[subcategory],
        confidence=1.0 if reply else 0.0,
        tone="neutral",
        language=safety.get("language") or "und",
        safety_flags=safety_flags,
        entities={} if safety_flags else extract_entities(body.text, operation_intent),
        summary=topic.title if topic else "Ответ клиента на уточнение",
        reply=reply,
        operator_draft=draft_for_operator(reply),
        usage=usage,
        versions=versions,
        routing=RoutingAdvice(
            first_queue=queue, reason=reason, requires_hitl_review=queue == "HITL",
            answer_origin="public_knowledge" if reply else None,
        ),
    )
