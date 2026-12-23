"""Support agent HTTP API."""

from contextlib import asynccontextmanager
import os
import re

from fastapi import FastAPI, Header, HTTPException

from agent.deepseek import DeepSeekGateway
from agent.entities import extract_entities
from agent.generation import check_grounded_reply, draft_for_operator
from agent.retrieval import ANSWER_TOPICS, load_knowledge_index, matching_answer_topic
from agent.routing_client import RoutingClient, RoutingUnavailable
from app.pipeline.contract import AgentRequest, AgentResponse, Reply, RoutingAdvice, Usage, Versions
from routing.knowledge_taxonomy import TOPICS_BY_ID
from routing.main import process_message
from routing.runtime import load_routing_models


VERSIONS = Versions(model="local-routing-v6", prompt="extractive-rag-stub-v4", taxonomy="knowledge-base-89")
_CONTEXT_QUESTION = re.compile(
    r"(?:а\s+)?(?:где (?:именно|это (?:найти|посмотреть)|е[её] (?:найти|скачать)|его (?:найти|посмотреть))|"
    r"в каком разделе(?: приложения)?|как (?:это сделать|е[её] скачать|его посмотреть))[?.! ]*",
    re.IGNORECASE,
)
_CONTEXT_REASONS = {
    "standard_first_line_service", "missing_topic_requires_clarification",
    "knowledge_topic_unresolved", "knowledge_topic_requires_specialist",
}


def _reply_for(result: dict, gateway: DeepSeekGateway | None) -> tuple[str | None, Reply | None, Usage]:
    question = result["normalized_text"]
    classification = result["classification"] or {}
    topic = matching_answer_topic(question) or classification.get("subcategory")
    if topic not in ANSWER_TOPICS:
        return None, None, Usage()
    hits = load_knowledge_index().search(question, topic, TOPICS_BY_ID[topic].sections)
    if result["first_queue"] != "L1" or result["requires_human_confirmation"]:
        gateway = None
    reply, usage = check_grounded_reply(question, hits, topic, gateway)
    return topic, reply, usage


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

    message = {
        "request_id": body.request_id,
        "text": body.text,
        "channel": body.channel,
        "client_segment": body.client.segment if body.client else None,
        "attachments_meta": [attachment.model_dump() for attachment in body.attachments_meta],
    }
    result = _route_message(message)
    gateway = getattr(app.state, "deepseek", None)
    current_classification = result["classification"] or {}
    faq_topic, grounded = None, None
    usage = Usage()
    queried_context = False
    if (body.history and not body.attachments_meta and not result["safety"]["is_blocked"]
            and result["reason"] in _CONTEXT_REASONS
            and current_classification.get("operation_intent") != "execute"
            and _CONTEXT_QUESTION.fullmatch(body.text.strip())):
        previous = next((item for item in reversed(body.history) if item.author != "agent"), None)
        if previous and previous.author == "client":
            context = _route_message({**message, "text": previous.text})
            if context["first_queue"] == "L1" and not context["requires_hitl_review"]:
                faq_topic, grounded, usage = _reply_for(context, gateway)
                queried_context = gateway is not None and not context["requires_human_confirmation"] and faq_topic is not None
                if grounded is not None:
                    result = context
    classification = result["classification"] or {}
    knowledge = classification.get("knowledge_topic") or {}
    subcategory = classification.get("subcategory") or "other"
    reason = result["reason"]
    queue = result["first_queue"]
    safety = result["safety"]
    clarification = result["clarification_question"]
    entities = {} if safety["is_blocked"] else extract_entities(body.text, current_classification.get("operation_intent"))
    category = classification.get("category") or "other"
    summary = knowledge.get("subcategory_title", "Обращение требует уточнения или ручной проверки")
    if not body.attachments_meta and not safety["is_blocked"] and not result["requires_hitl_review"]:
        if grounded is None and not queried_context:
            faq_topic, grounded, usage = _reply_for(result, gateway)
        if faq_topic and grounded is not None and queue == "L1":
            topic = TOPICS_BY_ID[faq_topic]
            category, subcategory, summary = topic.category, topic.id, topic.title
    reply = grounded if queue == "L1" and not result["requires_human_confirmation"] else None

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
            "model": f"{VERSIONS.model}/{gateway.model}", "prompt": "extractive-rag-deepseek-v3",
        }),
        routing=RoutingAdvice(first_queue=queue, reason=reason, requires_hitl_review=result["requires_hitl_review"]),
    )
