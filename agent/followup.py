"""Classify a customer's answer to an agent's clarification using the full conversation."""

import re

from agent.deepseek import FollowupClassification
from app.pipeline.contract import AgentRequest, Reply, Usage
from app.pipeline.public_terms import RATE_CLARIFICATION
from routing.clean import clean_text
from routing.knowledge_documents import load_knowledge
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


def _named_deposit(body: AgentRequest, text: str) -> Reply | None:
    if (not body.history or body.history[-1].author != "agent" or body.history[-1].text != RATE_CLARIFICATION
            or body.attachments_meta or (body.client and body.client.segment == "private")):
        return None
    name = re.fullmatch(r"(?:(?:по )?(?:вклад[уеа]?|депозит[уеа]?) )?[«\"]?([а-яё -]+)[»\"]?[.!?]*", text, re.I)
    if not name:
        return None
    lines = load_knowledge().text.splitlines()
    header = "| Вклад | Срок | Ставка, годовых | Пополнение | Снятие |"
    if header not in lines:
        return None
    start = lines.index(header)
    for i in range(start + 2, len(lines)):
        if not lines[i].startswith("|"):
            break
        cells = [part.strip() for part in lines[i].strip("|").split("|")]
        if len(cells) != 5 or cells[0].strip("«»").casefold() != name[1].strip().casefold():
            continue
        note = next((j for j in range(i + 1, len(lines)) if lines[j].startswith("Точная ставка зависит")), None)
        if note is None:
            return None
        return Reply(text=f"Вклад {cells[0]} на срок {cells[1]} — {cells[2]} годовых. {lines[note]}",
                     sources=[f"source/knowledge#L{start+1}-L{i+1}", f"source/knowledge#L{note+1}"],
                     grounding=1)
    return None


def resolve_followup(body, gateway, deadline):
    text = clean_text(body.text, collapse_repeats=False)
    safety = assess_safety(text)
    usage = Usage()
    classification = None
    risk = safety["block_reason"] if safety["is_blocked"] else _mandatory_review(text, None)
    named = None
    if not risk:
        named = _named_deposit(body, text)
        if named:
            classification = FollowupClassification("deposit_rates", "other", "L1", text, None)
        elif gateway:
            classification, usage = gateway.classify_followup(body, deadline=deadline)
            risk = _mandatory_review(text, classification)
    topic = TOPICS_BY_ID.get(classification.subcategory) if classification else None
    suggested_queue = classification.first_queue if classification else "L2"
    queue = "L1" if gateway or named else "L2"
    reason = "llm_followup_pending_validation" if queue == "L1" else "llm_followup_specialist"
    if risk or suggested_queue == "HITL":
        queue, reason = "HITL", risk or "llm_followup_hitl"
    elif suggested_queue == "L1" and topic and classification.operation_intent in {"other", "procedure"}:
        reason = "llm_followup_public_knowledge"
    return {
        "followup": True, "safety": safety, "first_queue": queue, "reason": reason,
        "normalized_text": classification.resolved_question if classification else text,
        "requires_hitl_review": queue == "HITL",
        "requires_human_confirmation": queue != "L1" or bool(body.client and body.client.segment == "private"),
        "classification": {
            "category": topic.category if topic else "other", "subcategory": topic.id if topic else "other",
            "operation_intent": classification.operation_intent if classification else "uncertain",
        },
    }, named, usage
