"""Validate semantic plans and keep client facts linked to their original messages."""

from decimal import Decimal, InvalidOperation
import logging
import re

from routing.clean import clean_text
from routing.knowledge_taxonomy import TOPICS_BY_ID
from routing.safegate import redact_pii

_LOG = logging.getLogger(__name__)

def dialogue_text(text):
    # Financial quantities and durations must survive. Remove identifiers and secrets.
    text = redact_pii(clean_text(text, collapse_repeats=False))
    text = re.sub(r"((?:пароль|пин[ -]?код|cvv|cvc|код\s+(?:из\s+)?(?:смс|sms|подтверждения))\s*(?:[:=—-]\s*)?)\d+",
                  r"\1[REDACTED:secret]", text, flags=re.I)
    return re.sub(r"((?:номер\s+(?:карты|сч[её]та|паспорта|договора)|серия\s+паспорта)\s*(?:№\s*)?(?:[:=—-]\s*)?)\d(?:[ -]?\d)*",
                  r"\1[REDACTED:identifier]", text, flags=re.I)


def client_messages(context):
    return {i: dialogue_text(item.text) for i, item in enumerate(context.history) if item.author == "client"} | {
        len(context.history): dialogue_text(context.text)
    }


_FACT_ROLES = {"target_amount", "initial_balance", "monthly_contribution", "horizon_months", "other"}


def fact_role(fact):
    """Normalize semantic labels emitted by the planner; never extract a value from free text."""
    role = fact.get("role")
    if isinstance(role, str) and role in _FACT_ROLES - {"other"}:
        return role
    name = str(fact.get("name", "")).strip().casefold()
    if name in _FACT_ROLES:
        return name
    if "целев" in name or name in {"сумма накоплений", "цель накопления", "желаемая сумма"}:
        return "target_amount"
    if ("начальн" in name or "исходн" in name) and any(word in name for word in ("баланс", "капитал", "сумм", "остаток")):
        return "initial_balance"
    if "ежемесячн" in name and "взнос" in name:
        return "monthly_contribution"
    if name in {"срок накопления", "горизонт накопления", "горизонт стратегии"}:
        return "horizon_months"
    return "other"


def parse_dialogue_plan(result, context):
    if not isinstance(result, dict):
        _LOG.warning("Semantic plan invalid request=%s field=root", context.request_id)
        return None
    goal, facts, tasks = (result.get(key) for key in ("goal", "facts", "tasks"))
    if not isinstance(goal, str) or not 1 <= len(goal.strip()) <= 2000:
        _LOG.warning("Semantic plan invalid request=%s field=goal", context.request_id)
        return None
    if not isinstance(facts, list) or len(facts) > 30 or not isinstance(tasks, list) or not 1 <= len(tasks) <= 5:
        _LOG.warning("Semantic plan invalid request=%s field=facts_or_tasks", context.request_id)
        return None
    messages = client_messages(context)
    checked_facts = []
    for fact_index, fact in enumerate(facts):
        if not isinstance(fact, dict):
            _LOG.warning("Semantic fact rejected request=%s fact_index=%d field=object", context.request_id, fact_index)
            continue
        name, value, unit, quote, index = (fact.get(key) for key in ("name", "value", "unit", "quote", "message_index"))
        if type(value) in (int, float):
            number = Decimal(str(value))
            if not number.is_finite():
                return None
            value = format(number, "f")
        if isinstance(index, str) and index.isdecimal() and len(index) < 10:
            index = int(index)
        if isinstance(quote, str) and type(index) is int and index in messages:
            match = re.search(re.escape(quote), messages[index], re.I)
            if match:
                quote = match[0]
        if isinstance(quote, str) and quote and (type(index) is not int or index not in messages or quote not in messages[index]):
            # Recover a mistaken message index only from an exact, unique client quote.
            matches = [(i, match[0]) for i, message in messages.items()
                       if (match := re.search(re.escape(quote), message, re.I))]
            if len(matches) == 1:
                index, quote = matches[0]
        if (not all(isinstance(item, str) and 1 <= len(item.strip()) <= 500 for item in (name, value, unit, quote))
                or type(index) is not int or index not in messages or quote not in messages[index]
                or "[REDACTED" in quote or any(dialogue_text(item) != item for item in (name, value, unit, quote))):
            _LOG.warning("Semantic fact rejected request=%s fact_index=%d field=shape_or_provenance", context.request_id, fact_index)
            continue
        checked = {"name": name, "value": value, "unit": unit, "quote": quote, "message_index": index}
        role = fact_role(fact)
        if role != "other" or fact.get("role") == "other":
            checked["role"] = role
        checked_facts.append(checked)
    checked_tasks = []
    from agent.calculator import TOOLS
    for task_index, task in enumerate(tasks):
        if not isinstance(task, dict):
            return None
        topic, text, tool = (task.get(key) for key in ("topic", "text", "tool"))
        if isinstance(tool, str) and tool in TOOLS:
            tool = "calculator"
        if (not isinstance(topic, str) or topic not in {*TOPICS_BY_ID, "other"}
                or not isinstance(text, str) or not 1 <= len(text.strip()) <= 1000
                or tool not in ("rag", "calculator")):
            _LOG.warning("Semantic plan invalid request=%s task_index=%d field=topic_text_or_tool", context.request_id, task_index)
            return None
        checked_tasks.append({"topic": topic, "text": dialogue_text(text), "tool": tool})
    return {"goal": dialogue_text(goal), "facts": checked_facts, "tasks": checked_tasks}


def numeric_fact_matches(value, fact):
    """Check a tool argument against a normalized quantity chosen by the model."""
    try:
        return Decimal(str(value)) == Decimal(fact["value"])
    except (InvalidOperation, ValueError):
        return str(value) == fact["value"]


def matching_argument_fact(key, value, fact):
    role = fact_role(fact)
    unit = fact["unit"].casefold()
    if key == "target_amount" and role != "target_amount":
        return False
    if key in {"principal", "initial_balance"} and role in {"target_amount", "monthly_contribution"}:
        return False
    if key == "initial_balance" and role != "initial_balance":
        return False
    if key in {"horizon_months", "months"} and unit == "years":
        try:
            return Decimal(str(value)) == Decimal(fact["value"]) * 12
        except (InvalidOperation, ValueError):
            return False
    return numeric_fact_matches(value, fact)


def recover_argument_source(key, value, facts):
    """Recover an omitted reference only when a typed, matching client fact is unambiguous."""
    candidates = []
    for index, fact in enumerate(facts):
        role = fact_role(fact)
        unit = fact["unit"].casefold()
        if key in {"target_amount", "initial_balance"}:
            compatible = role == key and unit in {"rub", "руб", "рубли"}
        elif key == "principal":
            compatible = role == "initial_balance" and unit in {"rub", "руб", "рубли"}
        elif key in {"horizon_months", "months"}:
            compatible = role == "horizon_months" and unit in {"months", "years"}
        elif key == "annual_rate":
            compatible = unit in {"percent", "%"} and ("ставк" in fact["name"].casefold() or fact["name"] == "annual_rate")
        else:
            compatible = False
        if compatible and matching_argument_fact(key, value, fact):
            candidates.append(f"fact:{index}")
    return candidates if len(candidates) == 1 else []


def semantic_calculation_plan(name, arguments, facts, passages):
    from agent.calculation_plan import CalculationPlan
    from agent.calculator import ParameterError, ParameterGate

    if not isinstance(arguments, dict):
        raise ParameterError("Ожидались аргументы калькулятора")
    parameters = {key: value for key, value in arguments.items() if key != "argument_sources"}
    mapping = arguments.get("argument_sources")
    if mapping is None:
        mapping = {}
    if not isinstance(mapping, dict):
        raise ParameterError("Источники аргументов должны быть объектом")
    sources = {}
    references = []
    for key, value in parameters.items():
        labels = mapping.get(key)
        if isinstance(labels, str):
            labels = [labels]
        if labels is None or labels == []:
            labels = recover_argument_source(key, value, facts)
            if not labels and name == "calculate_monthly_contribution" and key == "contribution_timing" and value in ("start", "end"):
                labels = ["scenario"]
            if not labels:
                raise ParameterError(f"Нет однозначного источника аргумента {key}")
        if not isinstance(labels, list) or not labels or not all(isinstance(label, str) for label in labels):
            raise ParameterError("Неверные ссылки на исходные данные")
        resolved = []
        client_facts = []
        for label in labels:
            match = re.fullmatch(r"(fact|passage):(\d{1,3})", label)
            if label == "scenario" and ((name == "calculate_reinvestment" and key in {"annual_rate", "cycle_months"})
                    or (name == "calculate_monthly_contribution" and key in {"annual_rate", "contribution_timing"})):
                resolved.append("scenario_assumption")
            elif match and match[1] == "fact" and int(match[2]) < len(facts):
                fact = facts[int(match[2])]
                client_facts.append(fact)
                resolved.append("client_input:" + str(fact["message_index"]))
            elif match and match[1] == "passage" and int(match[2]) < len(passages):
                ref = passages[int(match[2])].source
                resolved.append(ref)
                references.append(ref)
            else:
                raise ParameterError("Ссылка на исходные данные отсутствует")
        if key in {"principal", "amount", "horizon_months", "months", "target_amount", "initial_balance"}:
            if not any(matching_argument_fact(key, value, fact) for fact in client_facts):
                raise ParameterError(f"Аргумент {key} не подтверждён фактом с подходящей ролью и значением")
        sources[key] = list(dict.fromkeys(resolved))
    ParameterGate.check(name, parameters, sources)
    return CalculationPlan(name, parameters, sources, tuple(dict.fromkeys(references)))
