"""Adaptive execution of the agent's read-only plans."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
import json
import logging
import os
import re
from time import monotonic

from agent.calculation_plan import NeedParameters, calculator_topic, plan_calculation
from agent.calculator import ParameterError, call_tool
from agent.ensemble import generate_reviewed
from agent.followup import resolve_followup
from agent.retrieval import Passage, load_knowledge_index, matching_answer_topic, search_question
from agent.public_guides import guide_for
from agent.evidence import EvidenceGate, hybrid_search, metadata, source_text
from agent.entities import extract_entities
from agent.dialogue import semantic_calculation_plan
from agent.generation import draft_for_operator, faq_evidence
from agent.validators import NAMES, basic_checks, validate_math, verdict
from app.pipeline.contract import (
    AgentResponse, Reply, RoutingAdvice, SupervisorTrace, Usage, Versions,
)
from routing.knowledge_taxonomy import TOPICS_BY_ID

_LOG = logging.getLogger(__name__)

_QUESTION_START = r"(?:как|где|куда|когда|сколько|како\w*|можно ли|есть ли|что такое|рассчитайте|посчитайте|расскажите|объясните)"
_SPLIT = re.compile(r"[?;]\s*(?=" + _QUESTION_START + r"\b)|\s+(?:и|а также|заодно)\s+(?=" + _QUESTION_START + r"\b)", re.I)
_COMPLEX = re.compile(r"\b(?:сравните|сравнить|в чем разница|в чём разница|чем отличается|какие различия|в каких случаях)\b", re.I)
_SIMPLE_FOLLOWUP = re.compile(r"^(?:что (?:делать|мне делать)|как быть|куда обратиться|что посоветуете)[?! .]*$", re.I)
_DEPENDENT_FOLLOWUP = re.compile(
    r"^(?:сколько\s+(?:я|у меня|мне|уже)\b|как\s+(?:ее|её|его|это|их)\b|"
    r"когда\s+(?:у меня|мне)\b|где\s+(?:ее|её|его|это|их)\b)", re.I,
)
_SAFE_REASONS = {"standard_first_line_service", "missing_topic_requires_clarification",
                 "knowledge_topic_requires_specialist", "operation_procedure_question"}
_LABELS = {"income": "Доход", "total": "Итого", "payment": "Ежемесячный платёж",
           "overpayment": "Переплата", "fee": "Комиссия", "cashback": "Кешбэк"}


def total_usage(usages):
    return Usage(tokens_in=sum(u.tokens_in for u in usages), tokens_out=sum(u.tokens_out for u in usages),
                 cost_usd=sum(u.cost_usd for u in usages))


def independent_questions(text):
    parts = [part.strip(" ,;") for part in _SPLIT.split(text) if part.strip(" ,;")]
    if len(parts) <= 1 or any(_SIMPLE_FOLLOWUP.fullmatch(part) or _DEPENDENT_FOLLOWUP.search(part) for part in parts[1:]):
        return [text]
    return parts


def allowed(route):
    classification = route.get("classification") or {}
    return (not route["safety"]["is_blocked"] and not route["requires_hitl_review"]
            and not route["requires_human_confirmation"] and route["first_queue"] != "HITL"
            and classification.get("operation_intent") in {"other", "procedure"}
            and route["reason"] in _SAFE_REASONS)


@dataclass
class Task:
    text: str
    topic: str
    tool: bool = False
    route: dict | None = None


@dataclass
class TaskResult:
    response_type: str | None = None
    validator_route: str | None = None
    classified_type: str | None = None
    clarification_plan: dict | None = None
    blocker: str | None = None
    validator_reason: str | None = None
    review_queue: str | None = None
    operator_draft: Reply | None = None
    tool_messages: list[dict] = field(default_factory=list)
    reply: Reply | None = None
    validations: list = field(default_factory=list)
    claims: list = field(default_factory=list)
    calculations: list = field(default_factory=list)
    usages: list = field(default_factory=list)
    models: list = field(default_factory=list)
    attempts: int = 0
    clarification: str | None = None
    revisions: list = field(default_factory=list)
    evidence: list = field(default_factory=list)


def describe_sources(sources, topic):
    try:
        version, effective = metadata()
    except ValueError:
        version, effective = None, None
    scope = TOPICS_BY_ID[topic].category_title if topic in TOPICS_BY_ID else topic
    result = []
    for source in sources:
        fragment = source_text(source)
        conditions = [line for line in fragment.splitlines() if re.search(
            r"если|при |кроме|до |от |лимит|зависит|только|не ", line, re.I)]
        result.append(dict(source=source, fragment=fragment, product_scope=scope, version=version,
                           effective_from=effective.isoformat() if effective else None, conditions=conditions))
    return result


class RequiredReview(Exception):
    def __init__(self, route):
        self.route = route


def _format_calculation(calc):
    p = calc.parameters
    lines = []
    if "principal" in p:
        lines.append(f"При заданных вами параметрах: сумма {p['principal']} ₽, ставка {p['annual_rate']}% годовых.")
    if "amount" in p:
        lines.append(f"Сумма {p['amount']} ₽, ставка {p['rate']}%.")
    if "start" in p:
        start, end = date.fromisoformat(p["start"]), date.fromisoformat(p["end"])
        lines.append(f"Период с {start:%d.%m.%Y} по {end:%d.%m.%Y} ({calc.intermediate['days']} дн.).")
    if "months" in p:
        lines.append(f"Срок {p['months']} мес.")
    if p.get("cashflows"):
        lines.append("Изменения остатка: " + ", ".join(f"{f['date']} — {f['amount']} ₽" for f in p["cashflows"]) + ".")
    if "already_earned" in p:
        lines.append(f"Уже начислено {p['already_earned']} бонусов, месячный лимит {p['monthly_cap']}.")
    if "free_remaining" in p:
        lines.append(f"Остаток бесплатного лимита {p['free_remaining']} ₽.")
    unit = " бонусов" if calc.tool == "calculate_cashback" else " ₽"
    lines.extend(f"{_LABELS[key]} — {value.replace('.', ',')}{unit}." for key, value in calc.result.items())
    lines.extend(calc.assumptions)
    return " ".join(lines)


def _aggregate(results):
    outcomes = []
    for name in NAMES:
        checks = [check for result in results for check in result.validations if check.validator == name]
        failures = [issue for check in checks if check.status == "fail" for issue in check.issues]
        if failures:
            outcomes.append(checks[0].model_copy(update={"status": "fail", "issues": failures}))
        elif len(checks) != len(results):
            outcomes.append(verdict(name, "Проверка части плана не выполнена"))
        else:
            outcomes.append(verdict(name, applicable=any(check.status == "pass" for check in checks)))
    return outcomes


class Supervisor:
    def __init__(self, gateway, router, embed=None, *, revision_limit=None, budget=33, fast_answer=None):
        self.gateway = gateway
        self.router = router
        self.embed = embed
        self.fast_answer = fast_answer
        configured = int(os.getenv("AGENT_MAX_REVISIONS", "3")) if revision_limit is None else revision_limit
        self.revision_limit = min(3, max(0, configured))
        self.deadline = monotonic() + budget
        self.planning_usage = []

    def review_topics(self, body, route):
        primary = (route.get("classification") or {}).get("subcategory") or "other"
        topics = [primary]
        if route["safety"]["is_blocked"]:
            return topics
        parts = independent_questions(route["normalized_text"])
        if len(parts) <= 1:
            return topics
        for part in parts[:5]:
            if monotonic() >= self.deadline:
                break
            try:
                result = self.router({"request_id": body.request_id, "text": part, "channel": body.channel,
                                      "client_segment": body.client.segment if body.client else None,
                                      "attachments_meta": []})
            except Exception:
                break
            topic = (result.get("classification") or {}).get("subcategory")
            if topic and topic not in topics and len(topics) < 5:
                topics.append(topic)
        return topics

    def _plan(self, body, route, *, force=False):
        text = route["normalized_text"]
        parts = independent_questions(text)
        calculation = calculator_topic(text)
        if not (force or len(parts) > 1 or calculation):
            return None
        if len(parts) > 5:
            return []
        tasks = []
        for part in parts:
            task_route = route if len(parts) == 1 else self.router({
                "request_id": body.request_id, "text": part, "channel": body.channel,
                "client_segment": body.client.segment if body.client else None, "attachments_meta": [],
            })
            if not allowed(task_route):
                if task_route["first_queue"] == "HITL" or task_route["requires_hitl_review"]:
                    raise RequiredReview(task_route)
                return []
            topic = calculator_topic(part) or (task_route.get("classification") or {}).get("subcategory")
            if topic is None or topic not in TOPICS_BY_ID:
                return []
            tasks.append(Task(part, topic, calculator_topic(part) is not None, task_route))
        # Two related questions about one topic can use the existing complete
        # FAQ path. Only distinct independently answerable topics split.
        if len(tasks) > 1 and len({task.topic for task in tasks}) == 1 and not any(task.tool for task in tasks):
            return None
        return tasks

    def _calculate(self, task):
        result = TaskResult()
        try:
            plan = plan_calculation(task.text, task.topic)
            for attempt in range(self.revision_limit + 1):
                result.attempts = attempt + 1
                calculation = plan.execute()
                text = _format_calculation(calculation)
                result.validations = basic_checks(text, plan.references, plan=plan, calculation=calculation)
                if all(check.status != "fail" for check in result.validations):
                    result.calculations = [asdict(calculation)]
                    result.claims = [{"claim": text, "sources": list(plan.references), "tool": calculation.tool}]
                    result.evidence = describe_sources(plan.references, task.topic)
                    result.reply = Reply(text=text, sources=list(plan.references), grounding=1)
                    return result
                result.revisions.append({"status": "REVISE", "attempt": attempt + 1,
                                         "issues": [i.model_dump() for v in result.validations for i in v.issues]})
        except NeedParameters as exc:
            result.clarification = str(exc)
            result.validations = [verdict("math", str(exc)), verdict("completeness", "Требуются параметры клиента")]
        except (ParameterError, ValueError, ArithmeticError, KeyError, TypeError):
            result.validations = [verdict("math", "Не удалось подтвердить параметры или формулу")]
        return result

    def _retrieve(self, task, expanded):
        dates = extract_entities(task.text).get("dates", [])
        as_of = date.fromisoformat(dates[0]) if len(dates) == 1 else date.today()
        if as_of > date.today():
            return []
        try:
            terms = hybrid_search().search(task.text, task.topic, embed=self.embed, expanded=expanded, as_of=as_of)
        except ValueError:
            # Unversioned DOCX can still be searched lexically; do not infer historical terms.
            return []
        if EvidenceGate.check(terms, task.topic, as_of=as_of):
            return []
        return [item.passage for item in terms]

    def _local_answer(self, task):
        result = TaskResult()
        if self.fast_answer is not None:
            _, reply, usage, public = self.fast_answer(task.route)
            if reply and public:
                result.validations = basic_checks(reply.text, reply.sources)
                if all(v.status != "fail" for v in result.validations):
                    result.reply = reply
                    result.claims = [{"claim": reply.text, "sources": reply.sources}]
                    result.evidence = describe_sources(reply.sources, task.topic)
                    result.usages.append(usage)
                    result.attempts = 1
                    return result
        result.validations = [verdict("grounding", "Нет локального ответа")]
        return result

    def route(self, body, text):
        return self.router({"request_id": body.request_id, "text": text, "channel": body.channel,
                            "client_segment": body.client.segment if body.client else None,
                            "attachments_meta": [item.model_dump() for item in body.attachments_meta]})

    def process(self, body, versions, local_response):
        named = None
        followup = body.is_clarification_reply or bool(
            self.gateway and any(item.author in {"agent", "operator"} for item in body.history))
        if self.gateway is None and body.is_clarification_reply and len(body.history) >= 2:
            previous, question = body.history[-2:]
            topic = calculator_topic(previous.text) if previous.author == "client" else None
            if topic and question.author == "agent":
                try:
                    plan_calculation(previous.text, topic)
                except NeedParameters:
                    combined = previous.text + "\n" + body.text
                    if len(combined) <= 4000:
                        body = body.model_copy(update={"text": combined})
                        followup = False
                except (ValueError, KeyError, TypeError):
                    pass
        if followup:
            route, named, usage = resolve_followup(body, self.gateway, self.deadline)
            self.planning_usage.append(usage)
        else:
            route = self.route(body, body.text)

        if self.gateway is not None or followup:
            response = self._supervise(body, route, versions, named)
        else:
            response = self.run(body, route, versions) or local_response(self, body, route)
        if not response.operator_draft:
            response.operator_draft = draft_for_operator(response.reply, response.subcategory, response.routing.reason)
        if response.needs_clarification and not response.routing.requires_hitl_review:
            response.routing.first_queue = "L1"
            response.complexity = "simple"
        return response

    def _passages(self, tasks, expanded, references, *, semantic=False):
        index = load_knowledge_index()
        passages = [Passage("calculation", ref, source_text(ref), "") for ref in references]
        for task in tasks:
            topic = TOPICS_BY_ID.get(task.topic)
            sections = topic.sections if topic else None
            if task.topic.startswith("deposit_"):
                passages.extend(p for p in index.passages
                                if "Калькулятора точной доходности на демосайте нет" in p.text)
            if task.tool and not semantic:
                continue
            hits = index.search(task.text, task.topic, sections) if topic and not task.route.get("followup") else []
            approved = faq_evidence(task.text, hits, task.topic)
            if not approved and guide_for(task.text, task.topic) == "transfer_limit_setup":
                approved = [hit for hit in hits if hit.passage.guide == "transfer_limit_setup"]
            passages.extend(hit.passage for hit in approved)
            if topic and (expanded or not semantic and (_COMPLEX.search(task.text) or len(task.text) > 160)):
                passages.extend(self._retrieve(task, expanded=True))
            if not approved or expanded or not approved[0].passage.guide:
                passages.extend(index.search_public(task.text, sections, limit=12,
                                                    answer_topic=task.topic if task.route.get("followup") else None))
        return list(dict.fromkeys(passages))

    def _request_semantic_tool(self, body, task, facts, passages):
        invocation, usage = self.gateway.request_semantic_calculation(
            body, task.text, facts, [p.text for p in passages], deadline=self.deadline)
        if invocation is None:
            error = "Модель не вернула вызов инструмента"
            _LOG.warning("Tool failure request=%s topic=%s stage=selection reason=%s", body.request_id, task.topic, error)
            return None, None, usage, [], error
        try:
            args = json.loads(invocation.arguments)
            plan = semantic_calculation_plan(invocation.name, args, facts, passages)
            calculation = call_tool(plan.tool, plan.parameters, plan.sources)
            if validate_math(plan, calculation).status != "pass":
                raise ParameterError("Ошибка независимого расчёта")
        except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
            error = str(exc) if isinstance(exc, ParameterError) else type(exc).__name__
            _LOG.warning("Tool failure request=%s topic=%s tool=%s stage=execution reason=%s",
                         body.request_id, task.topic, invocation.name, error)
            return None, None, usage, [], error
        _LOG.info("Tool success request=%s topic=%s tool=%s", body.request_id, task.topic, plan.tool)
        return plan, calculation, usage, invocation.continuation(asdict(calculation)), None

    def _supervise(self, body, route, versions, named):
        safety = route["safety"]
        classification = route.get("classification") or {}
        topic = classification.get("subcategory") or "other"
        question = search_question(route)
        reason = route["reason"]
        queue = route["first_queue"]
        review = route["requires_hitl_review"]
        blocked = safety["is_blocked"] or queue == "HITL"
        human = (blocked or review or route["requires_human_confirmation"] or bool(body.attachments_meta)
                 or (body.client is not None and body.client.segment == "private"))
        needs_question = route.get("needs_clarification", False)
        result = TaskResult()
        tasks = []
        calculations = []
        references = list(named.sources) if named else []
        missing = []
        dialogue_plan = None
        if not blocked and self.gateway:
            dialogue_plan, usage = self.gateway.plan_dialogue(body, question, deadline=min(self.deadline, monotonic() + 8))
            result.usages.append(usage)
            result.models.append(self.gateway.model)
            if dialogue_plan is None and monotonic() + 10 < self.deadline:
                dialogue_plan, usage = self.gateway.plan_dialogue(
                    body, question, deadline=min(self.deadline, monotonic() + 6),
                    feedback="Предыдущий план не принят. Верни корректные facts с дословными цитатами и индексацией клиентских сообщений, "
                             "а также задачи с допустимыми topic и tool. Если нужен расчёт, выдели calculator-подзадачу.")
                result.usages.append(usage)
                result.models.append(self.gateway.model)
        if not blocked:
            planned_tasks = dialogue_plan["tasks"] if dialogue_plan else None
            parts = ([task["text"] for task in planned_tasks] if planned_tasks else
                     [question] if self.gateway else independent_questions(question))
            human = human or len(parts) > 5
            for index, part in enumerate(parts[:5]):
                part_route = route if len(parts) == 1 and not planned_tasks else self.route(body, part)
                if part_route["first_queue"] == "HITL" or part_route["safety"]["is_blocked"]:
                    blocked = review = human = True
                    queue, reason = "HITL", part_route["reason"]
                    break
                review = review or part_route["requires_hitl_review"]
                if planned_tasks:
                    # The model decides the semantic topic and tool. The router still checks risk.
                    planned = planned_tasks[index]
                    tasks.append(Task(part, planned["topic"], planned["tool"] == "calculator",
                                      {**part_route, "followup": True}))
                    if part_route["requires_human_confirmation"]:
                        human = True
                    continue
                calc_topic = calculator_topic(part) if not self.gateway else None
                faq = None if part_route.get("followup") else matching_answer_topic(part)
                sub = calc_topic or faq or (part_route.get("classification") or {}).get("subcategory") or topic
                tasks.append(Task(part, sub, bool(calc_topic), part_route))
                if part_route["requires_human_confirmation"]:
                    human = True
        human = human or review
        if not blocked and self.gateway:
            try:
                def execute_tools():
                    tool_tasks = [task for task in tasks if task.tool]
                    if not dialogue_plan or not tool_tasks:
                        return
                    tool_passages = self._passages(tasks, False, references, semantic=True)
                    with ThreadPoolExecutor(max_workers=min(5, len(tool_tasks))) as pool:
                        outputs = list(pool.map(lambda task: self._request_semantic_tool(
                            body, task, dialogue_plan["facts"], tool_passages), tool_tasks))
                    for task, (plan, calculation, usage, messages, error) in zip(tool_tasks, outputs):
                        result.usages.append(usage)
                        result.models.append(self.gateway.model)
                        if plan is None:
                            missing.append("Ошибка инструмента: " + error + ". Подзадача: " + task.text)
                            continue
                        if any(existing.tool == plan.tool and existing.parameters == plan.parameters
                               for existing, _ in calculations):
                            missing.append("Расчёт повторяет уже проверенный сценарий: " + task.text)
                            continue
                        calculations.append((plan, calculation))
                        references.extend(plan.references)
                        result.tool_messages.extend(messages)

                def replan(feedback):
                    nonlocal dialogue_plan
                    revised, usage = self.gateway.plan_dialogue(
                        body, question, feedback=feedback, previous_plan=dialogue_plan,
                        previous_calculations=[asdict(c) for _, c in calculations],
                        deadline=min(self.deadline, monotonic() + 8))
                    result.usages.append(usage)
                    result.models.append(self.gateway.model)
                    if revised is None:
                        return False
                    revised_tasks = []
                    for planned in revised["tasks"]:
                        part_route = self.route(body, planned["text"])
                        if part_route["first_queue"] == "HITL" or part_route["safety"]["is_blocked"] or part_route["requires_hitl_review"]:
                            result.review_queue = "HITL"
                            return False
                        if part_route["requires_human_confirmation"]:
                            return False
                        revised_tasks.append(Task(planned["text"], planned["topic"], planned["tool"] == "calculator",
                                                  {**part_route, "followup": True}))
                    dialogue_plan = revised
                    tasks[:] = revised_tasks
                    calculations.clear()
                    missing.clear()
                    references[:] = list(named.sources) if named else []
                    result.tool_messages.clear()
                    execute_tools()
                    return True

                execute_tools()
                def retrieve(expanded):
                    passages = self._passages(tasks, expanded, references, semantic=bool(dialogue_plan))
                    result.evidence = [{"source": p.source, "section": p.section} for p in passages]
                    return passages

                generate_reviewed(self, body, question, retrieve, calculations, missing, result, reason,
                                  dialogue_plan=dialogue_plan, allow_revision=not human,
                                  replan=replan, current_plan=lambda: dialogue_plan)
            except (ValueError, RuntimeError, OSError, ArithmeticError, KeyError) as exc:
                result.validations = [verdict("math" if isinstance(exc, ParameterError) else "grounding",
                                              "Ошибка подготовки источников или расчёта")]
        elif named:
            result.reply = named
            result.validations = basic_checks(named.text, named.sources)
            if any(c.status == "fail" for c in result.validations):
                result.reply = None
        if result.review_queue:
            human = True
            queue = result.review_queue
            if queue == "HITL":
                review = True
            reason = "validator_hitl" if queue == "HITL" else "validator_l2"
        if needs_question and not result.clarification and reason in {"rate_product_missing", "account_balance_unavailable"}:
            human = True
        candidate = result.reply
        if candidate and result.clarification and body.history and body.history[-1].author == "agent":
            if body.history[-1].text.strip().casefold() == result.clarification.casefold():
                human = True
        calculator_reply = bool(candidate and not candidate.sources and calculations and candidate.grounding == 1
                                and result.classified_type == "final_answer")
        if candidate and not candidate.sources and not result.clarification and not calculator_reply:
            human = True
        clarification = result.clarification if not human else None
        reply = candidate if not human and not clarification else None
        status = "PASS" if reply else "CLARIFY" if clarification else "NEED_HUMAN"
        if status != "NEED_HUMAN":
            queue = "L1"
        elif queue != "HITL":
            queue = "L2"
        if not result.validations:
            result.validations = [verdict("policy", "Требуется ручная проверка")]
        intents = list(dict.fromkeys(t.topic for t in tasks)) or [topic]
        strategy = "ensemble" if self.gateway and result.attempts else "local"
        trace = SupervisorTrace(status=status, strategy=strategy, intents=intents, attempts=result.attempts,
            response_type=result.response_type,
            validator_route=result.validator_route, classified_type=result.classified_type,
            validator_reason=result.validator_reason, clarification_plan=result.clarification_plan, blocker=result.blocker,
            validations=result.validations, claims=result.claims, calculations=[asdict(c) for _, c in calculations],
            models=result.models, revisions=result.revisions,
            plan=[{"topic": t.topic, "tool": "calculator" if t.tool else "rag", "text": t.text,
                   "semantic_plan": dialogue_plan is not None} for t in tasks],
            evidence=result.evidence)
        if self.gateway:
            versions = versions.model_copy(update={"model": self.gateway.model, "prompt": "ensemble-v1"})
        return AgentResponse(category=classification.get("category") or "other", subcategory=topic,
            complexity={"L1": "simple", "L2": "complex", "HITL": "escalation"}[queue],
            priority="critical" if safety["is_blocked"] or reason == "suspected_fraud" else "high" if review else "normal",
            intents=intents, confidence=float(bool(reply)), tone="neutral", language=safety.get("language") or "und",
            safety_flags=[reason] if safety["is_blocked"] else [],
            entities={} if blocked else {"facts": dialogue_plan["facts"]} if dialogue_plan else (
                {} if self.gateway else extract_entities(question, classification.get("operation_intent"))),
            summary=TOPICS_BY_ID[topic].title if topic in TOPICS_BY_ID else "Обращение клиента",
            reply=reply, operator_draft=draft_for_operator(result.operator_draft or candidate, topic, reason),
            needs_clarification=bool(clarification), clarify_question=clarification,
            usage=total_usage(self.planning_usage + result.usages), versions=versions, supervisor=trace,
            routing=RoutingAdvice(first_queue=queue, reason=reason, requires_hitl_review=review,
                answer_origin=("calculator" if calculator_reply else "public_knowledge") if reply else None, verified_plan=bool(reply)))

    def run(self, body, route, versions: Versions, *, force=False):
        if body.attachments_meta or not allowed(route):
            return None
        try:
            tasks = self._plan(body, route, force=force)
        except RequiredReview as exc:
            risky = exc.route
            topic = (route.get("classification") or {}).get("subcategory") or "other"
            category = (route.get("classification") or {}).get("category") or "other"
            topics = self.review_topics(body, route)
            return AgentResponse(category=category, subcategory=topic, priority="high", complexity="escalation",
                                 confidence=0, tone="neutral", intents=topics, versions=versions,
                                 routing=RoutingAdvice(first_queue="HITL", reason=risky["reason"], requires_hitl_review=True),
                                 supervisor=SupervisorTrace(status="NEED_HUMAN", strategy="multi_intent", intents=topics,
                                                            validations=[verdict("policy", "Нужна обязательная проверка одной из частей")]))
        except (ValueError, RuntimeError, OSError):
            return None
        if tasks is None:
            return None
        if not tasks:
            topic = (route.get("classification") or {}).get("subcategory") or "other"
            category = (route.get("classification") or {}).get("category") or "other"
            topics = self.review_topics(body, route)
            return AgentResponse(category=category, subcategory=topic, priority="normal", complexity="complex",
                                 confidence=0, tone="neutral", intents=topics, versions=versions,
                                 summary="Нужна проверка всех частей обращения",
                                 routing=RoutingAdvice(first_queue="L2", reason="supervisor_unresolved_plan"),
                                 usage=total_usage(self.planning_usage),
                                 supervisor=SupervisorTrace(status="NEED_HUMAN", strategy="multi_intent",
                                                            intents=topics, validations=[
                                                                verdict("completeness", "Не все части обращения безопасно разрешимы")]))
        strategy = "multi_intent" if len(tasks) > 1 else "calculator" if tasks[0].tool else "reasoning_rag"
        def solve(task):
            try:
                return self._calculate(task) if task.tool else self._local_answer(task)
            except (ValueError, RuntimeError, OSError, ArithmeticError, KeyError):
                return TaskResult(validations=[verdict("grounding", "Не удалось выполнить подзадачу")])

        if len(tasks) > 1:
            with ThreadPoolExecutor(max_workers=min(3, len(tasks))) as pool:
                results = list(pool.map(solve, tasks))
        else:
            results = [solve(tasks[0])]
        validations = _aggregate(results)
        reply = None
        clarification = next((r.clarification for r in results if r.clarification), None)
        if all(r.reply for r in results) and all(check.status != "fail" for check in validations):
            text = "\n\n".join(r.reply.text for r in results)
            sources = list(dict.fromkeys(s for r in results for s in r.reply.sources))
            if len(text) <= 4000:
                reply = Reply(text=text, sources=sources, grounding=1)
            else:
                validations = [verdict("quality", "Объединённый ответ превышает допустимую длину") if v.validator == "quality"
                               else v for v in validations]
        # A missing parameter cannot make another failed subtask autonomous.
        has_hard_failure = any(not r.reply and not r.clarification for r in results)
        status = "PASS" if reply else "CLARIFY" if clarification and not has_hard_failure else "NEED_HUMAN"
        topics = list(dict.fromkeys(task.topic for task in tasks))
        routed_topic = (route.get("classification") or {}).get("subcategory")
        primary = TOPICS_BY_ID[routed_topic] if routed_topic in topics and strategy == "multi_intent" else TOPICS_BY_ID[topics[0]]
        trace = SupervisorTrace(status=status, strategy=strategy, intents=topics,
                                attempts=max(r.attempts for r in results), validations=validations,
                                claims=[claim for r in results for claim in r.claims],
                                calculations=[calc for r in results for calc in r.calculations],
                                models=list(dict.fromkeys(model for r in results for model in r.models)),
                                revisions=[revision for r in results for revision in r.revisions],
                                plan=[{"topic": task.topic, "tool": "calculator" if task.tool else "rag",
                                       "status": "PASS" if r.reply else "CLARIFY" if r.clarification else "NEED_HUMAN",
                                       "sources": r.reply.sources if r.reply else [],
                                       "evidence": r.evidence,
                                       "missing_information": r.clarification}
                                      for task, r in zip(tasks, results)])
        return AgentResponse(category=primary.category, subcategory=primary.id, complexity="complex",
                             priority="normal", intents=topics, confidence=1.0 if reply else 0.0, tone="neutral",
                             language=route["safety"].get("language") or "und", summary=primary.title,
                             reply=reply, operator_draft=draft_for_operator(reply),
                             needs_clarification=status == "CLARIFY",
                             clarify_question=clarification if status == "CLARIFY" else None,
                             usage=total_usage(self.planning_usage + [u for r in results for u in r.usages]), versions=versions,
                             supervisor=trace, routing=RoutingAdvice(
                                 first_queue="L1" if reply else "L2", reason="supervisor_" + status.lower(),
                                 answer_origin="public_knowledge" if reply else None, verified_plan=bool(reply)))


def finalize(response: AgentResponse, question: str = ""):
    """Every path, including a fast checked FAQ, ends at the decision gate."""
    if response.supervisor is not None:
        return response
    status = "CLARIFY" if response.needs_clarification else "NEED_HUMAN"
    validations = []
    claims = []
    if response.reply:
        context_ok = True
        if re.search(r"по состоянию на|тариф на дату|ставк\w* на дату", question, re.I):
            try:
                _, effective = metadata()
                dates = extract_entities(question).get("dates", [])
                context_ok = bool(dates) and all(effective <= date.fromisoformat(d) <= date.today() for d in dates)
            except ValueError:
                context_ok = False
        validations = basic_checks(response.reply.text, response.reply.sources,
                                   safe=not response.safety_flags and bool(response.routing)
                                   and not response.routing.requires_hitl_review, context_ok=context_ok)
        if all(check.status != "fail" for check in validations):
            status = "PASS"
            originals = {source: source_text(source) for source in response.reply.sources}
            for part in re.split(r"(?<=[.!?])\s+|\n+", response.reply.text):
                if part.strip():
                    exact = [source for source, original in originals.items() if part.strip() in original]
                    claims.append({"claim": part, "sources": exact or response.reply.sources})
        else:
            response.reply = None
            response.confidence = 0.0
            response.complexity = "complex"
            response.routing = RoutingAdvice(first_queue="L2", reason="supervisor_validation_failed")
    else:
        validations = [
            verdict("grounding", applicable=False), verdict("math", applicable=False),
            verdict("completeness", "Нет готового подтверждённого ответа"),
            verdict("context", applicable=False), verdict("quality", applicable=False),
            verdict("policy", "Требуется сотрудник" if response.routing and response.routing.requires_hitl_review
                    or response.safety_flags else None, applicable=False),
        ]
    response.supervisor = SupervisorTrace(status=status,
        strategy="fast_rag" if status == "PASS" else "clarification" if status == "CLARIFY" else "human_review",
        intents=response.intents, validations=validations, claims=claims, attempts=1 if validations else 0,
        plan=[{"topic": response.subcategory, "tool": "rag", "status": status,
               "sources": response.reply.sources if response.reply else [],
               "evidence": describe_sources(response.reply.sources, response.subcategory)}] if response.reply else
             [{"topic": topic, "status": status} for topic in response.intents])
    return response
