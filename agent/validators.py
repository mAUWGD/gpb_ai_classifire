"""Structured validation of drafts before a response can be delivered."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import re

from agent.calculator import Calculation, money
from agent.calculation_plan import CalculationPlan
from agent.evidence import metadata, source_text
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
        _, effective = metadata()
        return effective <= date.today()
    except ValueError:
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


def audit_checks(audit, text, passages, *, calculations=()):
    """Validate the independent model's schema, claim coverage and references."""
    invalid = [verdict(name, "Проверка не вернула полный структурированный результат") for name in NAMES if name != "math"]
    if not isinstance(audit, dict) or set(audit) != {"claims", "checks"}:
        return invalid, []
    claims, checks = audit["claims"], audit["checks"]
    names = set(NAMES) - {"math"}
    if not isinstance(claims, list) or not claims or not isinstance(checks, dict) or set(checks) != names:
        return invalid, []
    mapped = []
    remaining = text
    try:
        for claim in claims:
            if not isinstance(claim, dict) or set(claim) != {"text", "passage_ids"}:
                raise ValueError
            span, ids = claim["text"], claim["passage_ids"]
            if (not isinstance(span, str) or not span.strip() or span not in remaining
                    or not isinstance(ids, list) or (not ids and not span.strip().endswith("?"))
                    or any(type(i) is not int or not 0 <= i < len(passages) for i in ids)):
                raise ValueError
            if not ids and re.search(r"[.!?]\s+\w", span.strip()):
                return invalid, []
            remaining = remaining.replace(span, "", 1)
            originals = [source_text(source) for i in ids
                         for source in (passages[i].source, *passages[i].related_sources)]
            digits = _numbers(span)
            supported = _numbers("\n".join(originals))
            for calculation in calculations:
                supported.update(Decimal(value) for value in calculation.result.values())
            if digits - supported:
                checks["grounding"].append({"claim": span, "reason": "Число отсутствует в источнике",
                                            "recommended_action": "repeat_retrieval"})
            mapped.append({"claim": span, "sources": list(dict.fromkeys(passages[i].source for i in ids))})
        if re.search(r"\w", remaining):
            raise ValueError
        outcomes = []
        for name in NAMES:
            if name == "math":
                continue
            issues = checks[name]
            if not isinstance(issues, list) or any(not isinstance(issue, dict) for issue in issues):
                raise ValueError
            outcome = ValidationResult(validator=name, status="fail" if issues else "pass",
                                       issues=[ValidationIssue.model_validate(issue) for issue in issues])
            outcomes.append(outcome)
        return outcomes, mapped
    except (ValueError, TypeError, KeyError, AttributeError):
        return invalid, []


def summary_checks(audit, text, passages, calculations, *, clarification=False):
    reviews, claims = audit_checks(audit, text, passages, calculations=[c for _, c in calculations])
    sources = list(dict.fromkeys(source for claim in claims for source in claim["sources"]))
    for passage in passages:
        if passage.source in sources:
            sources.extend(ref for ref in passage.related_sources if ref not in sources)
    checks = {check.validator: check for check in basic_checks(text, sources)}
    if clarification and not sources and claims and all(c["claim"].strip().endswith("?") for c in claims):
        checks["grounding"] = verdict("grounding", applicable=False)
    for check in reviews:
        if check.status == "fail" and checks[check.validator].status != "fail":
            checks[check.validator] = check
    if re.search(r"\b(?:ожидайте|дождитесь|подождите)\b.{0,50}(?:оператор|специалист)|"
                 r"\b(?:переда[мю]|переведу)\b.{0,45}(?:оператор|специалист)", text, re.I):
        checks["quality"] = verdict("quality", "Дайте ответ по существу вместо обещания перевода")

    for plan, calculation in calculations:
        check = validate_math(plan, calculation)
        required = {Decimal(value) for value in calculation.result.values()}
        if not required <= _numbers(text):
            check = verdict("math", "В ответе пропущен или изменён результат калькулятора")
        checks["math"] = check
        if check.status == "fail":
            break
    return list(checks.values()), claims, sources
