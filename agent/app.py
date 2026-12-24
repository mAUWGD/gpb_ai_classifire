"""Support agent HTTP API."""

from contextlib import asynccontextmanager
import os
import re

from fastapi import FastAPI, Header, HTTPException

from agent.deepseek import DeepSeekGateway
from agent.entities import extract_entities
from agent.followup import process_followup
from agent.generation import (
    answer_faq, answer_from_public_knowledge, draft_for_operator, eligible_public_question, faq_evidence,
)
from agent.public_guides import guide_for
from agent.retrieval import ANSWER_TOPICS, load_knowledge_index, matching_answer_topic
from agent.routing_client import RoutingClient, RoutingUnavailable
from app.pipeline.contract import AgentRequest, AgentResponse, Reply, RoutingAdvice, Usage, Versions
from routing.knowledge_taxonomy import TOPICS_BY_ID
from routing.main import process_message
from routing.runtime import load_routing_models


VERSIONS = Versions(model="local-routing-v9", prompt="extractive-rag-stub-v5", taxonomy="knowledge-base-89")
_CONTEXT_QUESTION = re.compile(
    r"(?:а\s+)?(?:где (?:именно|это (?:найти|посмотреть)|е[её] (?:найти|скачать)|его (?:найти|посмотреть))|"
    r"в каком разделе(?: приложения)?|как (?:это сделать|е[её] скачать|его посмотреть))[?.! ]*",
    re.IGNORECASE,
)
_CONTEXT_REASONS = {
    "standard_first_line_service", "missing_topic_requires_clarification",
    "knowledge_topic_unresolved", "knowledge_topic_requires_specialist",
}
_PUBLIC_SEARCH_REASONS = {
    "standard_first_line_service", "missing_topic_requires_clarification",
    "knowledge_topic_requires_specialist", "operation_procedure_question",
}


def _reply_for(
    result: dict, gateway: DeepSeekGateway | None, context: AgentRequest,
) -> tuple[str | None, Reply | None, Usage, bool]:
    question = result["normalized_text"]
    classification = result["classification"] or {}
    classified_topic = classification.get("subcategory")
    topic = matching_answer_topic(question) or classified_topic
    index = load_knowledge_index()
    l1 = result["first_queue"] == "L1"
    safety = result["safety"]
    can_use_model = (
        gateway is not None and not result["requires_human_confirmation"] and not result["requires_hitl_review"]
        and not safety["is_blocked"] and not safety.get("pii_types")
    )
    can_search_public = (
        can_use_model and result["reason"] in _PUBLIC_SEARCH_REASONS
        and classification.get("operation_intent") in {"other", "procedure"}
        and eligible_public_question(question, topic)
    )
    evidence = []
    if topic in ANSWER_TOPICS:
        sections = TOPICS_BY_ID[topic].sections
        hits = index.search(question, topic, sections)
        evidence = faq_evidence(question, hits, topic)
        if can_search_public and not evidence and guide_for(question, topic) == "transfer_limit_setup":
            # Confirm every part of the question from the transfer instructions, even if the request has two clauses.
            evidence = [hit for hit in hits if hit.passage.guide == "transfer_limit_setup"]
        if evidence and (not can_search_public or evidence[0].passage.guide is not None):
            faq_gateway = gateway if l1 and can_use_model else None
            reply, usage = answer_faq(question, evidence, faq_gateway, context=context)
            return topic, reply, usage, False

    if gateway is not None and can_search_public:
        sections = TOPICS_BY_ID[classified_topic].sections if classified_topic in TOPICS_BY_ID else None
        passages = [hit.passage for hit in evidence] + index.search_public(question, sections)
        reply, usage = answer_from_public_knowledge(question, list(dict.fromkeys(passages)), gateway, context=context)
        return topic, reply, usage, reply is not None
    return None, None, Usage(), False


@asynccontextmanager
async def lifespan(service: FastAPI):
    routing_url = os.getenv("ROUTING_URL", "").strip()
    if not routing_url:
        load_routing_models()
    load_knowledge_index()
    gateway = DeepSeekGateway.from_env()
    service.state.deepseek = gateway
    routing = RoutingClient(routing_url) if routing_url else None
    service.state.routing = routing
    try:
        yield
    finally:
        if routing is not None:
            routing.close()
        if gateway is not None:
            gateway.close()


app = FastAPI(title="GPB Routing Agent", version="1.0.0", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _route_message(message: dict) -> dict:
    routing = getattr(app.state, "routing", None)
    if routing is None:
        return process_message(message)
    try:
        return routing.route(message)
    except RoutingUnavailable as exc:
        raise HTTPException(status_code=503, detail="Routing service unavailable") from exc


@app.post("/v1/process", response_model=AgentResponse)
def process(body: AgentRequest, idempotency_key: str | None = Header(default=None)) -> AgentResponse:
    if body.idempotency_key != body.request_id or (idempotency_key is not None and idempotency_key != body.idempotency_key):
        raise HTTPException(status_code=400, detail="Idempotency key must match request_id")

    gateway = getattr(app.state, "deepseek", None)
    if body.is_clarification_reply:
        versions = VERSIONS.model_copy(update={
            "model": gateway.model if gateway is not None else "unavailable", "prompt": "llm-clarification-routing-v1",
        })
        return process_followup(body, gateway, versions)

    message = {
        "request_id": body.request_id,
        "text": body.text,
        "channel": body.channel,
        "client_segment": body.client.segment if body.client else None,
        "attachments_meta": [attachment.model_dump() for attachment in body.attachments_meta],
    }
    result = _route_message(message)
    current_classification = result["classification"] or {}
    faq_topic, grounded = None, None
    usage = Usage()
    public_knowledge = False
    queried_context = False
    if (body.history and not body.attachments_meta and not result["safety"]["is_blocked"]
            and result["reason"] in _CONTEXT_REASONS
            and current_classification.get("operation_intent") != "execute"
            and _CONTEXT_QUESTION.fullmatch(body.text.strip())):
        previous = next((item for item in reversed(body.history) if item.author != "agent"), None)
        if previous and previous.author == "client":
            context = _route_message({**message, "text": previous.text})
            if context["first_queue"] == "L1" and not context["requires_hitl_review"]:
                faq_topic, grounded, usage, public_knowledge = _reply_for(context, gateway, body)
                queried_context = gateway is not None and not context["requires_human_confirmation"] and faq_topic is not None
                if grounded is not None:
                    result = context
    classification = result["classification"] or {}
    knowledge = classification.get("knowledge_topic") or {}
    subcategory = classification.get("subcategory") or "other"
    reason = result["reason"]
    queue = result["first_queue"]
    safety = result["safety"]
    clarification = None
    entities = {} if safety["is_blocked"] else extract_entities(body.text, current_classification.get("operation_intent"))
    category = classification.get("category") or "other"
    summary = knowledge.get("subcategory_title", "Обращение требует уточнения или ручной проверки")
    if not body.attachments_meta and not safety["is_blocked"] and not result["requires_hitl_review"]:
        if grounded is None and not queried_context:
            faq_topic, grounded, usage, public_knowledge = _reply_for(result, gateway, body)
        if public_knowledge:
            queue, reason = "L1", "public_knowledge_answer"
        if faq_topic and grounded is not None and queue == "L1":
            topic = TOPICS_BY_ID[faq_topic]
            category, subcategory, summary = topic.category, topic.id, topic.title
    reply = grounded if queue == "L1" and not result["requires_human_confirmation"] else None
    if (reply is None and gateway is not None and result.get("needs_clarification")
            and queue == "L2" and not body.attachments_meta and not result["requires_human_confirmation"]
            and not result["requires_hitl_review"] and not safety["is_blocked"] and not safety.get("pii_types")):
        clarification, clarification_usage = gateway.clarify(body, reason)
        usage = Usage(
            tokens_in=usage.tokens_in + clarification_usage.tokens_in,
            tokens_out=usage.tokens_out + clarification_usage.tokens_out,
            cost_usd=usage.cost_usd + clarification_usage.cost_usd,
        )

    return AgentResponse(
        category=category,
        subcategory=subcategory,
        complexity={"L1": "simple", "L2": "complex", "HITL": "escalation"}[queue],
        priority=("critical" if safety["is_blocked"] or reason == "suspected_fraud"
                  else "high" if result["requires_hitl_review"] else "normal"),
        intents=[subcategory],
        confidence=1.0 if reply else 0.0,
        tone="neutral",
        language=safety.get("language") or "und",
        safety_flags=[safety["block_reason"]] if safety["is_blocked"] else [],
        entities=entities,
        summary=summary,
        reply=reply,
        operator_draft=draft_for_operator(grounded),
        needs_clarification=clarification is not None,
        clarify_question=clarification,
        usage=usage,
        versions=VERSIONS if gateway is None else VERSIONS.model_copy(update={
            "model": f"{VERSIONS.model}/{gateway.model}", "prompt": "grounded-rag-deepseek-v9",
        }),
        routing=RoutingAdvice(
            first_queue=queue, reason=reason, requires_hitl_review=result["requires_hitl_review"],
            answer_origin="public_knowledge" if public_knowledge else None,
        ),
    )
