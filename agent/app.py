"""Support agent HTTP API."""

from contextlib import asynccontextmanager
import os
import re
import logging

from fastapi import FastAPI, Header, HTTPException

from agent.deepseek import DeepSeekGateway
from agent.entities import extract_entities
from agent.generation import (
    answer_faq, draft_for_operator, faq_evidence,
)
from agent.retrieval import ANSWER_TOPICS, load_knowledge_index, matching_answer_topic, search_question
from agent.routing_client import RoutingClient, RoutingUnavailable
from agent.supervisor import Supervisor, finalize
from app.pipeline.contract import AgentRequest, AgentResponse, Reply, RoutingAdvice, Usage, Versions
from app.pipeline.public_terms import RATE_CLARIFICATION, TERMS_PATH, card_tariffs
from routing.knowledge_taxonomy import TOPICS_BY_ID
from routing.main import process_message
from routing.runtime import load_routing_models


VERSIONS = Versions(model="semantic-routing-v11", prompt="supervisor-v2", taxonomy="knowledge-base-89")
_TARIFF_LOOKUP = re.compile(
    r"(?:(?:подскажите|пожалуйста)[, ]+)?(?:как|где) (?:можно |мне )?(?:посмотреть|найти|узнать|проверить) "
    r"тариф[ыа]? (?:по|на|для) (?:дебетов\w+ )?карт\w*[?.! ]*", re.I,
)
_CONTEXT_QUESTION = re.compile(
    r"(?:а\s+)?(?:где (?:именно|это (?:найти|посмотреть)|е[её] (?:найти|скачать)|его (?:найти|посмотреть))|"
    r"в каком разделе(?: приложения)?|как (?:это сделать|е[её] скачать|его посмотреть))[?.! ]*",
    re.IGNORECASE,
)
_CONTEXT_REASONS = {
    "standard_first_line_service", "missing_topic_requires_clarification",
    "knowledge_topic_unresolved", "knowledge_topic_requires_specialist",
}


def _reply_for(result: dict) -> tuple[str | None, Reply | None, Usage, bool]:
    question = search_question(result)
    classification = result["classification"] or {}
    classified_topic = classification.get("subcategory")
    topic = matching_answer_topic(question) or classified_topic
    index = load_knowledge_index()
    l1 = result["first_queue"] == "L1"
    if l1 and _TARIFF_LOOKUP.fullmatch(question) and (terms := card_tariffs()):
        date, _, sources = terms
        text = f"Тарифы по дебетовым картам «Стандарт» и «Премиум» действуют с {date}. Открыть условия {TERMS_PATH}"
        return "debit_card_fees", Reply(text=text, sources=sources, grounding=1), Usage(), True
    if topic in ANSWER_TOPICS:
        hits = index.search(question, topic, TOPICS_BY_ID[topic].sections)
        evidence = faq_evidence(question, hits, topic)
        if evidence:
            reply, usage = answer_faq(question, evidence)
            return topic, reply, usage, bool(reply and l1 and not result["requires_human_confirmation"])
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
    if gateway is not None and routing is not None:
        # Warm before accepting an advanced request so corpus encoding does
        # not spend the per-request reasoning budget.
        from agent.evidence import hybrid_search
        try:
            hybrid_search().warm(routing.embed)
        except (RuntimeError, ValueError, OSError):
            logging.getLogger(__name__).warning("Dense index unavailable at startup; lexical retrieval remains available")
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
    routing = getattr(app.state, "routing", None)
    def embed(texts):
        if routing is not None:
            try:
                return routing.embed(texts)
            except RoutingUnavailable as exc:
                raise RuntimeError("Embedding service unavailable") from exc
        from routing.knowledge_matcher import local_encoder, encode
        encoder = local_encoder()
        if encoder is None:
            raise RuntimeError("Embedding model unavailable")
        return encode(encoder, texts)

    supervisor = Supervisor(gateway, _route_message, embed, fast_answer=_reply_for)
    return supervisor.process(body, VERSIONS, _local_response)


def _local_response(supervisor, body, result):
    current_classification = result["classification"] or {}
    grounded = None
    usage = Usage()
    public_knowledge = False
    if (body.history and not body.attachments_meta and not result["safety"]["is_blocked"]
            and result["reason"] in _CONTEXT_REASONS
            and current_classification.get("operation_intent") != "execute"
            and _CONTEXT_QUESTION.fullmatch(body.text.strip())):
        previous = next((item for item in reversed(body.history) if item.author != "agent"), None)
        if previous and previous.author == "client":
            context = supervisor.route(body, previous.text)
            if context["first_queue"] == "L1" and not context["requires_hitl_review"]:
                _, grounded, usage, public_knowledge = _reply_for(context)
                if grounded is not None:
                    result = context
    classification = result["classification"] or {}
    knowledge = classification.get("knowledge_topic") or {}
    subcategory = classification.get("subcategory") or "other"
    reason = result["reason"]
    queue = result["first_queue"]
    safety = result["safety"]
    clarification = None
    entities = {} if safety["is_blocked"] else extract_entities(
        body.text if not safety.get("pii_types") else result["normalized_text"],
        current_classification.get("operation_intent"),
    )
    category = classification.get("category") or "other"
    summary = knowledge.get("subcategory_title", "Обращение требует уточнения или ручной проверки")
    if reason == "troubleshooting_exhausted":
        summary = "Приложение не открывается после переустановки"
        grounded = Reply(text="Вижу, что переустановка не помогла. Уточните модель устройства, версию ОС "
                              "и что вы видите при запуске приложения.", grounding=0)
    elif not body.attachments_meta and not safety["is_blocked"] and not result["requires_hitl_review"]:
        if grounded is None:
            _, grounded, usage, public_knowledge = _reply_for(result)
        if public_knowledge:
            queue, reason = "L1", "public_knowledge_answer"
    reply = grounded if queue == "L1" and not result["requires_human_confirmation"] else None
    if reason == "rate_product_missing" and not result["requires_human_confirmation"]:
        clarification = RATE_CLARIFICATION
    return finalize(AgentResponse(
        category=category,
        subcategory=subcategory,
        complexity={"L1": "simple", "L2": "complex", "HITL": "escalation"}[queue],
        priority=("critical" if safety["is_blocked"] or reason == "suspected_fraud"
                  else "high" if result["requires_hitl_review"] else "normal"),
        intents=(supervisor.review_topics(body, result) if reply is None and not clarification
                 and not safety["is_blocked"] else [subcategory]),
        confidence=1.0 if reply else 0.0,
        tone="neutral",
        language=safety.get("language") or "und",
        safety_flags=[safety["block_reason"]] if safety["is_blocked"] else [],
        entities=entities,
        summary=summary,
        reply=reply,
        operator_draft=draft_for_operator(grounded, subcategory, reason),
        needs_clarification=clarification is not None,
        clarify_question=clarification,
        usage=usage,
        versions=VERSIONS,
        routing=RoutingAdvice(
            first_queue=queue, reason=reason, requires_hitl_review=result["requires_hitl_review"],
            answer_origin="public_knowledge" if public_knowledge else None,
        ),
    ), body.text)
