"""Classify a customer's answer to an agent's clarification using the full conversation."""

import re

from agent.deepseek import DeepSeekGateway, FollowupClassification
from agent.entities import extract_entities
from agent.generation import answer_from_public_knowledge, draft_for_operator, eligible_public_question
from agent.retrieval import load_knowledge_index
from app.pipeline.contract import AgentRequest, AgentResponse, Reply, RoutingAdvice, Usage, Versions
from app.pipeline.public_terms import RATE_CLARIFICATION
from routing.clean import clean_text
from routing.knowledge_taxonomy import KNOWLEDGE_PATH, TOPICS_BY_ID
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
    lines = KNOWLEDGE_PATH.read_text(encoding="utf-8").splitlines()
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
                     sources=[f"source/knowledge_base.md#L{start+1}-L{i+1}", f"source/knowledge_base.md#L{note+1}"],
                     grounding=1)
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
    elif not _mandatory_review(text, None) and (reply := _named_deposit(body, text)):
        classification = FollowupClassification("deposit_rates", "other", "L1", text, None)
        queue, reason = "L1", "deposit_product_terms"
        versions = versions.model_copy(update={"model": "local", "prompt": "deposit-table-v1"})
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
