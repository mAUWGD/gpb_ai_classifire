"""Support agent HTTP API."""

from contextlib import asynccontextmanager
import os
import re
import logging

from fastapi import FastAPI, Header, HTTPException

from agent.deepseek import DeepSeekGateway
from agent.calculation_plan import NeedParameters, calculator_topic, plan_calculation
from agent.entities import extract_entities
from agent.followup import process_followup
from agent.generation import (
    answer_faq, answer_from_public_knowledge, draft_for_operator, eligible_public_question, faq_evidence,
)
from agent.public_guides import guide_for
from agent.retrieval import ANSWER_TOPICS, load_knowledge_index, matching_answer_topic
from agent.routing_client import RoutingClient, RoutingUnavailable
from agent.supervisor import Supervisor, finalize
from app.pipeline.contract import AgentRequest, AgentResponse, Reply, RoutingAdvice, Usage, Versions
from app.pipeline.public_terms import RATE_CLARIFICATION, TERMS_PATH, card_tariffs
from routing.knowledge_taxonomy import TOPICS_BY_ID
from routing.main import process_message
from routing.runtime import load_routing_models


VERSIONS = Versions(model="semantic-routing-v11", prompt="supervisor-v1", taxonomy="knowledge-base-89")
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
_PUBLIC_SEARCH_REASONS = {
    "standard_first_line_service", "missing_topic_requires_clarification",
    "knowledge_topic_requires_specialist", "operation_procedure_question",
}


def _reply_for(
    result: dict, gateway: DeepSeekGateway | None, context: AgentRequest,
) -> tuple[str | None, Reply | None, Usage, bool]:
    question = result["normalized_text"]
    if result["safety"].get("pii_types"):
        question = re.sub(r"\s*(?:(?:телефон|тел\.|почта|e-?mail)[: ]+)?\[REDACTED:(?:email|phone)\][. ]*$",
                          "", question, flags=re.I)
    classification = result["classification"] or {}
    classified_topic = classification.get("subcategory")
    topic = matching_answer_topic(question) or classified_topic
    index = load_knowledge_index()
    l1 = result["first_queue"] == "L1"
    safety = result["safety"]
    if l1 and _TARIFF_LOOKUP.fullmatch(question) and (terms := card_tariffs()):
        date, _, sources = terms
        text = f"Тарифы по дебетовым картам «Стандарт» и «Премиум» действуют с {date}. Открыть условия {TERMS_PATH}"
        return "debit_card_fees", Reply(text=text, sources=sources, grounding=1), Usage(), True
    can_use_model = (
        gateway is not None and not result["requires_human_confirmation"] and not result["requires_hitl_review"]
        and not safety["is_blocked"]
    )
    can_search_public = (
        can_use_model and result["reason"] in _PUBLIC_SEARCH_REASONS
        and classification.get("operation_intent") in {"other", "procedure"}
        and eligible_public_question(question, topic, first_line=l1)
    )
    evidence = []
    if topic in ANSWER_TOPICS:
        sections = TOPICS_BY_ID[topic].sections
        hits = index.search(question, topic, sections)
        evidence = faq_evidence(question, hits, topic)
        if can_search_public and not evidence and guide_for(question, topic) == "transfer_limit_setup":
            # Confirm every part of the question from the transfer instructions, even if the request has two clauses.
            evidence = [hit for hit in hits if hit.passage.guide == "transfer_limit_setup"]
        local_faq = bool(evidence and not context.history and (
            re.search(r"\?\s*(?:мне |это )?(?:нужно |нужна |надо )?для ", question, re.I)
            or evidence[0].passage.guide == "history_export"
        ))
        if evidence and (local_faq or not can_search_public or evidence[0].passage.guide is not None):
            faq_gateway = gateway if l1 and can_use_model and not local_faq else None
            reply, usage = answer_faq(question, evidence, faq_gateway, context=context)
            return topic, reply, usage, bool(reply and l1 and not result["requires_human_confirmation"])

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
    calculation_continuation = False
    if body.is_clarification_reply and len(body.history) >= 2:
        previous, question = body.history[-2:]
        topic = calculator_topic(previous.text) if previous.author == "client" else None
        if topic and question.author == "agent":
            try:
                plan_calculation(previous.text, topic)
            except NeedParameters as missing:
                if str(missing) == question.text:
                    combined = previous.text + "\n" + body.text
                    if len(combined) <= 4000:
                        calculation_continuation = True
                        body = body.model_copy(update={"text": combined})
            except (ValueError, KeyError, TypeError):
                pass
    if body.is_clarification_reply and not calculation_continuation:
        versions = VERSIONS.model_copy(update={
            "model": gateway.model if gateway is not None else "unavailable", "prompt": "llm-clarification-routing-v1",
        })
        return finalize(process_followup(body, gateway, versions), body.text)

    message = {
        "request_id": body.request_id,
        "text": body.text,
        "channel": body.channel,
        "client_segment": body.client.segment if body.client else None,
        "attachments_meta": [attachment.model_dump() for attachment in body.attachments_meta],
    }
    result = _route_message(message)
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
    advanced = supervisor.run(body, result, VERSIONS)
    if advanced is not None:
        return advanced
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
        if grounded is None and not queried_context:
            faq_topic, grounded, usage, public_knowledge = _reply_for(result, gateway, body)
        if public_knowledge:
            queue, reason = "L1", "public_knowledge_answer"
    reply = grounded if queue == "L1" and not result["requires_human_confirmation"] else None
    if reason == "rate_product_missing" and not result["requires_human_confirmation"]:
        clarification = RATE_CLARIFICATION
    elif (reply is None and gateway is not None and result.get("needs_clarification")
            and queue == "L2" and not body.attachments_meta and not result["requires_human_confirmation"]
            and not result["requires_hitl_review"] and not safety["is_blocked"] and not safety.get("pii_types")):
        clarification, clarification_usage = gateway.clarify(body, reason)
        usage = Usage(
            tokens_in=usage.tokens_in + clarification_usage.tokens_in,
            tokens_out=usage.tokens_out + clarification_usage.tokens_out,
            cost_usd=usage.cost_usd + clarification_usage.cost_usd,
        )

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
    ), body.text)
