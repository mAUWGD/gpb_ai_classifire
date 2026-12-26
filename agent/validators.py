"""Structured validation of drafts before a response can be delivered."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import re

from agent.calculator import Calculation, ParameterGate, money
from agent.calculation_plan import CalculationPlan
from agent.evidence import document, metadata, source_text
from routing.knowledge_taxonomy import TOPICS_BY_ID
from routing.knowledge_documents import load_knowledge
from datetime import date
from app.pipeline.contract import ValidationIssue, ValidationResult


NAMES = ("grounding", "math", "completeness", "context", "quality", "policy")
ACTIONS = dict(grounding="repeat_retrieval", math="repeat_calculation", completeness="replan",
               context="repeat_retrieval", quality="regenerate", policy="need_human")
_UNSAFE = re.compile(r"(?:назовите|продиктуйте|сообщите|отправьте)\s+(?:мне |нам |оператору )?(?:пароль|пин-код|код из смс)"
                     r"|\b(?:я|мы)\s+(?:заблокировал\w*|перевел\w*|вернул\w*|изменил\w*|оформил\w*)"
                     r"|\[REDACTED[^\]]*\]|\[число\]", re.I)


def verdict(name, reason=None, claim="Ответ", *, applicable=True):
    return ValidationResult(validator=name, status="fail" if reason else "pass" if applicable else "not_applicable",
                            issues=[ValidationIssue(claim=claim, reason=reason,
                                                    recommended_action=ACTIONS[name])] if reason else [])


def validate_math(plan: CalculationPlan, calculation: Calculation):
    """Recompute independently using discounted payments or per-day balances."""
    try:
        p = plan.parameters
        if plan.tool == "calculate_loan_payment":
            principal = Decimal(p["principal"])
            r = Decimal(p["annual_rate"]) / 1200
            n = int(p["months"])
            factor = sum((1 + r) ** -i for i in range(1, n + 1))
            expected = {"payment": money(principal / factor), "total": money(principal / factor * n),
                        "overpayment": money(principal / factor * n - principal)}
        elif plan.tool == "calculate_transfer_fee":
            amount = Decimal(p["amount"])
            excess = max(0, amount - Decimal(p.get("free_remaining", "0")))
            fee = excess * Decimal(p["rate"]) / 100
            fee = sorted([Decimal(p.get("minimum_fee", "0")), fee,
                          Decimal(p.get("maximum_fee", "1000000000000"))])[1] if excess else Decimal(0)
            expected = {"fee": money(fee), "total": money(amount + fee)}
        elif plan.tool == "calculate_cashback":
            earned = Decimal(p["amount"]) / 100 * Decimal(p["rate"])
            expected = {"cashback": money(min(earned, Decimal(p["monthly_cap"]) - Decimal(p["already_earned"])))}
        elif plan.tool == "calculate_monthly_contribution":
            from decimal import localcontext, ROUND_CEILING
            with localcontext() as ctx:
                ctx.prec = 40
                rate = Decimal(p["annual_rate"]) / 1200
                n = int(Decimal(p["horizon_months"]))
                initial = Decimal(p.get("initial_balance", "0"))
                growth, factor = Decimal(1), Decimal(0)
                for _ in range(n):
                    growth *= 1 + rate
                    factor = factor * (1 + rate) + (1 + rate if p.get("contribution_timing") == "start" else 1)
                needed = max(Decimal(0), Decimal(p["target_amount"]) - initial * growth)
                expected = {"monthly_contribution": (needed / factor).quantize(Decimal("0.01"), rounding=ROUND_CEILING)}
        elif plan.tool == "calculate_reinvestment":
            from decimal import localcontext
            with localcontext() as ctx:
                ctx.prec = 40
                principal = Decimal(p["principal"])
                balance = principal
                remaining = int(Decimal(p["horizon_months"]))
                cycle = int(Decimal(p["cycle_months"]))
                rate = Decimal(p["annual_rate"]) / 1200
                while remaining:
                    months = min(cycle, remaining)
                    balance += balance * rate * months
                    remaining -= months
                expected = {"income": money(balance - principal), "total": money(balance)}
        else:
            from calendar import isleap
            from datetime import date, timedelta
            from agent.calculator import add_months

            start, end = date.fromisoformat(p["start"]), date.fromisoformat(p["end"])
            principal = Decimal(p["principal"])
            balance, income = principal, Decimal(0)
            capitalized = plan.tool == "calculate_capitalization"
            changes = {}
            for flow in p.get("cashflows", []):
                day = date.fromisoformat(flow["date"])
                changes[day] = changes.get(day, Decimal(0)) + Decimal(flow["amount"])
            day, month, coupon = start, 1, Decimal(0)
            while day < end:
                balance += changes.get(day, Decimal(0))
                coupon += balance / Decimal(366 if isleap(day.year) else 365) * Decimal(p["annual_rate"]) / 100
                day += timedelta(days=1)
                if day == add_months(start, month) or day == end:
                    income += coupon
                    if capitalized:
                        balance += coupon
                    coupon = Decimal(0)
                    month += 1
            expected = {"income": money(income), "total": money(principal + sum(changes.values()) + income)}
        actual = {key: Decimal(value) for key, value in calculation.result.items()}
        if actual != expected:
            return verdict("math", "Независимый расчёт дал другой результат")
    except (ValueError, KeyError, TypeError, ArithmeticError):
        return verdict("math", "Не удалось воспроизвести вычисление")
    return verdict("math")


def _grounding(sources):
    try:
        if not sources or not all(source_text(source).strip() for source in sources):
            raise ValueError
    except ValueError:
        return verdict("grounding", "Отсутствует оригинальный источник")
    return verdict("grounding")


def current_document():
    try:
        effective = load_knowledge().effective
        if effective is None:
            return True
        d, m, y = map(int, effective.split("."))
        return date(y, m, d) <= date.today()
    except (ValueError, OSError):
        return False


def basic_checks(text, sources, *, plan=None, calculation=None, safe=True, complete=True, context_ok=True):
    """Independent cheap checks run concurrently for expensive plan branches."""
    checks = [
        lambda: _grounding(sources),
        lambda: validate_math(plan, calculation) if plan and calculation else verdict("math", applicable=False),
        lambda: verdict("completeness", None if complete else "Есть нерешённый интент или часть вопроса"),
        lambda: verdict("context", None if context_ok and current_document()
                        else "Условия не применимы к этому продукту или периоду"),
        lambda: verdict("quality", None if 1 <= len(text.strip()) <= 4000 and re.search(r"\w", text)
                        else "Пустой или некорректно оформленный ответ"),
        lambda: verdict("policy", None if safe and not _UNSAFE.search(text) else "Нарушение границ полномочий"),
    ]
    # FAQ checks are tiny; avoid starting a pool per ordinary query.
    if plan:
        with ThreadPoolExecutor(max_workers=3) as pool:
            return list(pool.map(lambda check: check(), checks))
    return [check() for check in checks]


def _numbers(value):
    compact = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}(?:\D|$))", "", value)
    return {Decimal(n.replace(",", ".")) for n in re.findall(r"\d+(?:[.,]\d+)?", compact)}


def demo_calculator_conflict(text, question=""):
    """Reject a positive claim about a feature explicitly absent from the demo."""
    if not any("Калькулятора точной доходности на демосайте нет" in line for line in document()):
        return False
    if not re.search(r"вклад|депозит|доходност", question + " " + text, re.I):
        return False
    for sentence in re.split(r"(?<=[.!?;])\s+|\n+", text):
        if not re.search(r"калькулятор\w*", sentence, re.I):
            continue
        negative = re.search(
            r"калькулятор\w*[^.!?;]{0,80}(?:\bнет\b|\bотсутств\w*|\bнедоступ\w*|не\s+(?:предусмотр|реализован|доступ|работа))"
            r"|(?:\bнет\b|\bотсутств\w*|\bнедоступ\w*|не\s+(?:предусмотр|реализован|доступ))[^.!?;]{0,45}калькулятор",
            sentence, re.I,
        )
        real_app = re.search(r"\b(?:реальн\w*|полноценн\w*)\s+(?:банковск\w*\s+)?приложени\w*", sentence, re.I)
        positive = re.search(
            r"(?:покаж\w*|рассчит\w*|доступ\w*|\bесть\b|предусмотр\w*|откро\w*|воспольз\w*|"
            r"использ\w*|найд\w*|посмотр\w*|помож\w*|\bможно\b)[^.!?;]{0,80}калькулятор"
            r"|калькулятор\w*[^.!?;]{0,80}(?:покаж\w*|рассчит\w*|доступ\w*|\bесть\b|"
            r"предусмотр\w*|помож\w*|наход\w*|отображ\w*|в приложении)", sentence, re.I,
        )
        if positive and not negative and not (real_app and not re.search(r"демосайт", sentence, re.I)):
            return True
    return False


def is_pure_clarification(text):
    """Conservative local guard for the source-free clarification path."""
    parts = [part.strip(" \t—-•") for part in re.split(r"(?<=[.!?;])\s+|\n+", text)
             if part.strip(" \t—-•")]
    requested = False
    for part in parts:
        if re.fullmatch(r"(?:здравствуйте|добрый (?:день|вечер)|доброе утро|понимаю|понял[аи]?|"
                        r"спасибо|хорошо)[.!]?", part, re.I):
            continue
        if re.search(r"\b(?:установите|скачайте|откройте|обновите|переустановите|попробуйте|"
                     r"проверьте|посмотрите|перейдите|воспользуйтесь|настройте|найдите|ищите|"
                     r"пополните|оплатите|переведите|введите)\b", part, re.I):
            return False
        if part.endswith("?") or re.match(r"^(?:условно\s+)?(?:уточните|подскажите|укажите|сообщите|"
                                          r"скажите|напишите|опишите|назовите|выберите)\b", part, re.I):
            requested = True
            continue
        return False
    return requested


def delegates_unresolved_request(text, question):
    """Recognize a knowledge gap followed by a referral disguised as a final answer."""
    if re.search(r"(?:как|куда|где)\s+(?:мне\s+)?(?:обратиться|написать|связаться)", question, re.I):
        return False
    gap = re.search(r"не (?:описан|указан|подтвержд|могу подтвердить)|подтвержд[её]н только|нет (?:сведений|информации)", text, re.I)
    referral = re.search(r"(?:напишите|обратитесь|свяжитесь|сообщите)[^.!?]{0,80}(?:поддержк|специалист|оператор|в чат)", text, re.I)
    return bool(gap and referral)


def clarification_supported(plan, passages):
    if not isinstance(plan, dict) or not all(
        isinstance(plan.get(key), str) and plan[key].strip() for key in ("missing_fact", "next_step")
    ):
        return False
    basis = plan.get("basis")
    if not isinstance(basis, dict):
        return False
    if basis.get("kind") == "topic_choice":
        topics = basis.get("topics")
        return (isinstance(topics, list) and all(isinstance(t, str) and t in TOPICS_BY_ID for t in topics)
                and len(set(topics)) >= 2)
    if basis.get("kind") == "calculator":
        tool, arg = basis.get("tool"), basis.get("argument")
        return isinstance(tool, str) and isinstance(arg, str) and arg in ParameterGate.REQUIRED.get(tool, ())
    if basis.get("kind") == "passage":
        index, quote = basis.get("id"), basis.get("quote")
        return (type(index) is int and 0 <= index < len(passages) and isinstance(quote, str)
                and bool(quote.strip()) and quote.strip().casefold() in passages[index].text.casefold())
    return False


def route_review(audit, text, passages, calculations, *, missing=(), question="", require_context=False):
    """Evaluate the validator's whole-answer route and apply independent local checks."""
    if not isinstance(audit, dict) or not isinstance(audit.get("route"), str):
        return None
    declared = audit["route"].strip().upper()
    if declared == "HTIL":
        declared = "HITL"
    if declared not in ("L1", "L2", "HITL"):
        return None
    route = declared
    grounding_status = audit.get("grounding_status")
    if route == "L1" and grounding_status not in ("supported", "clarification_only", "calculation_only", "insufficient"):
        return None
    context_status = audit.get("context_status")
    if route == "L1" and require_context and context_status not in ("consistent", "conflict"):
        return None
    classified = audit.get("classified_type")
    if classified not in ("clarification", "final_answer"):
        if route == "L1":
            return None
        classified = None
    reason = audit.get("reason")
    reason = reason.strip()[:1000] if isinstance(reason, str) and reason.strip() else "Решение валидатора " + route
    ids = audit.get("passage_ids", [])
    if not isinstance(ids, list):
        ids = []
        if route == "L1":
            return None
    valid_ids = []
    for i in ids:
        if isinstance(i, str) and re.fullmatch(r"[0-9]{1,6}", i):
            i = int(i)
        if type(i) is int and 0 <= i < len(passages):
            valid_ids.append(i)
        elif route == "L1":
            return None
    if route == "L1" and "passage_ids" not in audit:
        return None
    sources = list(dict.fromkeys(source for i in valid_ids
                                 for source in (passages[i].source, *passages[i].related_sources)))
    checks = {check.validator: check for check in basic_checks(text, sources)}
    if route == "L1":
        if delegates_unresolved_request(text, question):
            checks["completeness"] = verdict("completeness", "Ответ передаёт нерешённый вопрос поддержке; требуется оператор")
        elif audit.get("blocker") in ("bank_knowledge", "human_access"):
            checks["completeness"] = verdict("completeness", reason)
        elif audit.get("blocker") == "repairable":
            checks["completeness"] = verdict("completeness", reason)
        if context_status == "conflict":
            checks["context"] = verdict("context", "Параметры или цель расходятся с исходным диалогом: " + reason)
        if grounding_status == "calculation_only":
            client_scenario = calculations and all(
                not plan.references and plan.sources.keys() == plan.parameters.keys()
                and all(refs and all(re.fullmatch(r"client_input(?::[0-9]+)?|scenario_assumption", ref)
                                     for ref in refs) for refs in plan.sources.values())
                for plan, _ in calculations
            )
            if classified == "final_answer" and client_scenario and not ids:
                checks["grounding"] = verdict("grounding")
            else:
                checks["grounding"] = verdict("grounding", "Для расчёта нужны проверенные вводные либо источник банковских условий")
        elif grounding_status == "clarification_only":
            if classified == "clarification" and is_pure_clarification(text):
                if not sources:
                    checks["grounding"] = verdict("grounding", applicable=False)
            else:
                checks["grounding"] = verdict("grounding", "Саммэри содержит рекомендации или утверждения, требующие источников")
        elif grounding_status == "supported" and any(
                ref not in sources for plan, _ in calculations for ref in plan.references):
            checks["grounding"] = verdict("grounding", "Не указан источник банковского условия расчёта")
        elif grounding_status == "insufficient":
            checks["grounding"] = verdict("grounding", "Не все существенные утверждения подтверждены: " + reason)
    if missing and classified == "final_answer":
        checks["completeness"] = verdict("completeness", "Запросите недостающие параметры")
    if (route == "L1" and classified == "final_answer" and grounding_status != "calculation_only" and not load_knowledge().effective
            and re.search(r"ставк\w*|тариф\w*|комисси\w*|лимит\w*", question, re.I)
            and _numbers(text)):
        checks["context"] = verdict("context", "Дата действия тарифов в DOCX не подтверждена")
    if route == "L1" and demo_calculator_conflict(text, question):
        checks["context"] = verdict("context", "Противоречие базе знаний: калькулятора точной доходности на демосайте нет")
    for plan, calculation in calculations:
        check = validate_math(plan, calculation)
        required = {Decimal(value) for value in calculation.result.values()}
        if classified == "final_answer" and not required <= _numbers(text):
            check = verdict("math", "В ответе пропущен или изменён результат калькулятора")
        checks["math"] = check
        if check.status == "fail":
            break
    if route == "HITL":
        checks["policy"] = verdict("policy", reason)
    elif route == "L2":
        checks["completeness"] = verdict("completeness", reason)
    if route == "L1" and any(v.status == "fail" for v in checks.values()):
        route = "HITL" if checks["policy"].status == "fail" else "L2"
        reason = "; ".join(i.reason for v in checks.values() for i in v.issues)
    if (route == "L1" and classified == "clarification" and
            (audit.get("blocker") != "client_input" or not clarification_supported(audit.get("clarification_plan"), passages))):
        return None  # Retry the audit once before handing off an unverified question.
    return route, declared, classified, reason, list(checks.values()), sources
