"""Read-only financial tools. Monetary results are rounded once, in kopecks."""
from calendar import isleap, monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP, ROUND_CEILING, localcontext


D = Decimal
CENT = D("0.01")


class ParameterError(ValueError):
    pass


def decimal(value, name, maximum="1000000000000", minimum="0"):
    try:
        if isinstance(value, (bool, float)):
            raise ValueError
        number = D(value)
        if not number.is_finite() or not D(minimum) <= number <= D(maximum):
            raise ValueError
        return number
    except (ValueError, TypeError, ArithmeticError):
        raise ParameterError(f"Недопустимый параметр: {name}") from None


def money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def date_value(value):
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ParameterError("Дата должна быть указана с годом") from None


def add_months(day, months):
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


@dataclass(frozen=True)
class Calculation:
    tool: str
    parameters: dict
    formula: str
    intermediate: dict
    result: dict
    assumptions: tuple[str, ...]
    sources: dict


def _result(tool, params, sources, formula, intermediate, result, assumptions):
    return Calculation(tool, params, formula, intermediate,
                       {key: str(money(value)) for key, value in result.items()},
                       tuple(assumptions), sources)


def _interest(tool, params, sources, *, capitalized=False, savings=False):
    starting = decimal(params.get("principal"), "сумма", minimum="0.01")
    rate = decimal(params.get("annual_rate"), "годовая ставка", maximum="100") / 100
    start, end = date_value(params.get("start")), date_value(params.get("end"))
    days = (end - start).days
    if not 0 < days <= 3660:
        raise ParameterError("Период должен составлять от 1 дня до 10 лет")
    flows = {}
    minimum = decimal(params.get("minimum_balance", "0"), "неснижаемый остаток")
    for flow in params.get("cashflows", []):
        day = date_value(flow["date"])
        if not start <= day < end:
            raise ParameterError("Дата пополнения или снятия вне периода")
        amount = decimal(flow["amount"], "изменение остатка", minimum="-1000000000000")
        flows[day] = flows.get(day, D(0)) + amount
    balance = starting
    income = accrued = D(0)
    installments = []
    period = 1
    next_payment = add_months(start, period)
    for offset in range(days):
        day = start + timedelta(days=offset)
        balance += flows.get(day, D(0))
        if balance < minimum:
            raise ParameterError("Остаток ниже заданного договорного минимума")
        accrued += balance * rate / (366 if isleap(day.year) else 365)
        if (capitalized or savings or params.get("payout") == "monthly") and day + timedelta(days=1) == next_payment:
            income += accrued
            if capitalized:
                balance += accrued
            installments.append((next_payment.isoformat(), str(money(accrued))))
            accrued = D(0)
            period += 1
            next_payment = add_months(start, period)
    income += accrued
    if capitalized:
        balance += accrued
    result = {"income": income, "total": starting + sum(flows.values(), D(0)) + income}
    assumptions = ["Расчёт до налогов, период [начало, конец).",
                   "Изменения остатка учитываются с указанной даты, ставка постоянна.",
                   "Ежемесячный расчёт по дате начала; договорный порядок округления может отличаться."]
    if savings:
        assumptions.append("Ежемесячные проценты выплачиваются отдельно и не увеличивают расчётный остаток.")
    elif capitalized:
        assumptions.append("Выплаты капитализируются ежемесячно.")
    elif params.get("payout") == "monthly":
        assumptions.append("Проценты выплачиваются отдельно ежемесячно.")
    else:
        assumptions.append("Проценты выплачиваются в конце срока в расчётном сценарии.")
    return _result(tool, params, sources, "Σ(остаток × ставка / 365 или 366)",
                   {"days": days, "payouts": installments, "cashflow_total": str(sum(flows.values(), D(0)))},
                   result, assumptions)


def calculate_deposit_income(params, sources):
    if params.get("payout") not in {"monthly", "at_end"}:
        raise ParameterError("Укажите выплату ежемесячно или в конце срока")
    return _interest("calculate_deposit_income", params, sources)


def calculate_capitalization(params, sources):
    return _interest("calculate_capitalization", params, sources, capitalized=True)


def calculate_savings_income(params, sources):
    return _interest("calculate_savings_income", params, sources, savings=True)


def calculate_loan_payment(params, sources):
    principal = decimal(params.get("principal"), "сумма кредита", minimum="0.01")
    rate = decimal(params.get("annual_rate"), "годовая ставка", maximum="100")
    months = decimal(params.get("months"), "срок", minimum="1", maximum="480")
    if months != months.to_integral_value() or params.get("payment_type") != "annuity":
        raise ParameterError("Для расчёта необходим целый срок в месяцах и аннуитет")
    r = rate / 1200
    payment = principal / months if r == 0 else principal * r / (1 - (1 + r) ** -int(months))
    return _result("calculate_loan_payment", params, sources, "P × i / (1 − (1+i)^−n), при i=0 P/n",
                   {"monthly_rate": str(r), "months": int(months)},
                   {"payment": payment, "total": payment * months, "overpayment": payment * months - principal},
                   ["Оценка равных ежемесячных платежей без дополнительных комиссий и страховки.",
                    "Фактический договорный график и полная стоимость кредита могут отличаться."])


def calculate_transfer_fee(params, sources):
    amount = decimal(params.get("amount"), "сумма перевода", minimum="0.01")
    rate = decimal(params.get("rate"), "тариф", maximum="100") / 100
    lower = decimal(params.get("minimum_fee", "0"), "минимальная комиссия")
    upper = decimal(params.get("maximum_fee", "1000000000000"), "максимальная комиссия")
    free = decimal(params.get("free_remaining", "0"), "остаток бесплатного лимита")
    maximum = decimal(params.get("maximum_transfer", "1000000000000"), "лимит операции")
    if lower > upper or amount > maximum:
        raise ParameterError("Сумма или диапазон комиссии вне условий тарифа")
    if free and amount > free and params.get("excess_only") is not True:
        raise ParameterError("Неизвестен порядок расчёта комиссии при пересечении лимита")
    taxable = max(amount - free, D(0))
    fee = min(max(taxable * rate, lower), upper) if taxable else D(0)
    return _result("calculate_transfer_fee", params, sources, "min(max(облагаемая сумма × ставка, минимум), максимум)",
                   {"taxable": str(taxable)}, {"fee": fee, "total": amount + fee},
                   ["Расчёт комиссии по указанному тарифу, без подтверждения возможности совершить перевод."])


def calculate_cashback(params, sources):
    amount = decimal(params.get("amount"), "сумма подходящих покупок")
    rate = decimal(params.get("rate"), "ставка кешбэка", maximum="100") / 100
    cap = decimal(params.get("monthly_cap"), "лимит бонусов")
    earned = decimal(params.get("already_earned"), "начислено за месяц")
    if params.get("eligible") is not True or earned > cap:
        raise ParameterError("Не подтверждены категория покупки или остаток лимита бонусов")
    raw = amount * rate
    return _result("calculate_cashback", params, sources, "min(сумма × ставка, лимит − начислено)",
                   {"before_cap": str(raw), "remaining_cap": str(cap - earned)},
                   {"cashback": min(raw, cap - earned)},
                   ["Расчёт бонусных баллов при заданной ставке и подходящих покупках. Правила округления банка могут отличаться."])


def calculate_reinvestment(params, sources):
    principal = decimal(params.get("principal"), "сумма", minimum="0.01")
    rate = decimal(params.get("annual_rate"), "годовая ставка", maximum="100") / 100
    horizon = decimal(params.get("horizon_months"), "горизонт", minimum="1", maximum="600")
    cycle = decimal(params.get("cycle_months"), "срок переоткрытия", minimum="1", maximum="600")
    if horizon != int(horizon) or cycle != int(cycle) or cycle > horizon:
        raise ParameterError("Сроки должны быть целыми месяцами, цикл не длиннее горизонта")
    count, remainder = divmod(int(horizon), int(cycle))
    total = principal * (1 + rate * cycle / 12) ** count * (1 + rate * remainder / 12)
    return _result("calculate_reinvestment", params, sources, "P × (1 + r × m/12)^n × (1 + r × остаток/12)",
                   {"cycles": count, "remaining_months": remainder}, {"income": total - principal, "total": total},
                   ["Условный сценарий с постоянной годовой ставкой, полным реинвестированием в конце каждого цикла, без налогов.",
                    "Будущие ставки и доступность вкладов не гарантированы; неполный последний цикл рассчитан пропорционально сроку."])


def calculate_monthly_contribution(params, sources):
    target = decimal(params.get("target_amount"), "целевая сумма", minimum="0.01")
    initial = decimal(params.get("initial_balance", "0"), "начальный капитал")
    rate = decimal(params.get("annual_rate"), "годовая ставка", maximum="100") / 1200
    months = decimal(params.get("horizon_months"), "горизонт", minimum="1", maximum="600")
    timing = params.get("contribution_timing", "end")
    if months != int(months) or timing not in {"start", "end"}:
        raise ParameterError("Нужны целое число месяцев и момент взноса start/end")
    n = int(months)
    growth = (1 + rate) ** n
    factor = (growth - 1) / rate if rate else D(n)
    if timing == "start":
        factor *= 1 + rate
    contribution = (max(D(0), target - initial * growth) / factor).quantize(CENT, rounding=ROUND_CEILING)
    return _result("calculate_monthly_contribution", params, sources,
                   "max(0, T - P × (1+i)^n) / F; F = ((1+i)^n-1)/i",
                   {"months": n, "contribution_timing": timing},
                   {"monthly_contribution": contribution},
                   ["Условная неизменная годовая ставка, ежемесячная капитализация, без налогов и комиссий.",
                    "Взносы в начале месяца." if timing == "start" else "Взносы в конце месяца.",
                    "Если начальный капитал не указан, расчёт ведётся с нуля. Взнос округлён вверх до копейки.",
                    "Будущая ставка и условия пополнения не гарантированы."])


TOOLS = {fn.__name__: fn for fn in (
    calculate_deposit_income, calculate_capitalization, calculate_savings_income,
    calculate_loan_payment, calculate_transfer_fee, calculate_cashback, calculate_reinvestment,
    calculate_monthly_contribution,
)}


class ParameterGate:
    """Validate the tool's declared input contract and provenance."""
    REQUIRED = {
        "calculate_deposit_income": {"principal", "annual_rate", "start", "end", "payout"},
        "calculate_capitalization": {"principal", "annual_rate", "start", "end"},
        "calculate_savings_income": {"principal", "annual_rate", "start", "end"},
        "calculate_loan_payment": {"principal", "annual_rate", "months", "payment_type"},
        "calculate_transfer_fee": {"amount", "rate"},
        "calculate_cashback": {"amount", "rate", "monthly_cap", "already_earned", "eligible"},
        "calculate_reinvestment": {"principal", "annual_rate", "horizon_months", "cycle_months"},
        "calculate_monthly_contribution": {"target_amount", "annual_rate", "horizon_months"},
    }
    OPTIONAL = {
        "calculate_deposit_income": {"cashflows", "minimum_balance"},
        "calculate_capitalization": {"cashflows", "minimum_balance"},
        "calculate_savings_income": {"cashflows", "minimum_balance"},
        "calculate_loan_payment": set(),
        "calculate_transfer_fee": {"minimum_fee", "maximum_fee", "free_remaining", "maximum_transfer", "excess_only"},
        "calculate_cashback": set(),
        "calculate_reinvestment": set(),
        "calculate_monthly_contribution": {"initial_balance", "contribution_timing"},
    }

    @classmethod
    def check(cls, name, parameters, sources):
        if name not in cls.REQUIRED or not isinstance(parameters, dict):
            raise ParameterError("Неизвестный инструмент или формат параметров")
        required = cls.REQUIRED[name]
        if not required <= parameters.keys() <= required | cls.OPTIONAL[name]:
            raise ParameterError("Неполный или неоднозначный набор параметров")
        if not isinstance(sources, dict) or not all(isinstance(sources.get(key), list) and sources[key]
                                                   and all(isinstance(s, str) and s for s in sources[key])
                                                   for key in parameters):
            raise ParameterError("Для каждого параметра требуется источник")
        flows = parameters.get("cashflows", [])
        if (not isinstance(flows, list) or len(flows) > 500 or
                any(not isinstance(flow, dict) or set(flow) != {"date", "amount"} for flow in flows)):
            raise ParameterError("Некорректный список изменений остатка")


def tool_schemas(*, semantic=False):
    """Native function schemas for the complete read-only calculator catalogue."""
    descriptions = {
        "calculate_deposit_income": "Доход по вкладу с отдельной выплатой процентов без капитализации.",
        "calculate_capitalization": "Доход по вкладу с ежемесячной капитализацией процентов.",
        "calculate_savings_income": "Доход накопительного счёта по ежедневным остаткам.",
        "calculate_loan_payment": "Аннуитетный платёж, переплата и общая сумма кредитных платежей.",
        "calculate_transfer_fee": "Комиссия и итоговая сумма перевода по подтверждённому тарифу.",
        "calculate_cashback": "Кешбэк по подходящим покупкам с учётом уже начисленных бонусов и лимита.",
        "calculate_reinvestment": "Условная долгосрочная доходность при регулярном переоткрытии вклада и реинвестировании всей суммы по постоянной ставке.",
        "calculate_monthly_contribution": "Минимальный регулярный ежемесячный взнос для накопления целевой суммы к заданному сроку при условной постоянной ставке и ежемесячной капитализации.",
    }
    labels = {
        "principal": "Начальная сумма в рублях", "annual_rate": "Точная годовая ставка в процентах",
        "amount": "Сумма перевода или подходящих покупок в рублях", "rate": "Точная ставка комиссии или кешбэка в процентах",
        "months": "Срок кредита в целых месяцах", "minimum_balance": "Неснижаемый остаток в рублях",
        "minimum_fee": "Минимальная комиссия в рублях", "maximum_fee": "Максимальная комиссия в рублях",
        "free_remaining": "Остаток бесплатного лимита в рублях", "maximum_transfer": "Лимит одного перевода в рублях",
        "monthly_cap": "Месячный лимит кешбэка", "already_earned": "Бонусы, уже начисленные за месяц",
        "horizon_months": "Полный горизонт стратегии в месяцах", "cycle_months": "Период переоткрытия вклада в месяцах",
        "target_amount": "Желаемая конечная сумма накоплений в рублях", "initial_balance": "Уже накопленный начальный капитал в рублях",
    }
    properties = {key: {"type": "string", "description": label + ". Передавай фактическое десятичное значение."}
                  for key, label in labels.items()}
    properties.update({
        "contribution_timing": {"type": "string", "enum": ["start", "end"], "description": "Взнос в начале или конце месяца (по умолчанию в конце)"},
        "start": {"type": "string", "description": "Дата начала, YYYY-MM-DD"},
        "end": {"type": "string", "description": "Дата окончания, YYYY-MM-DD"},
        "payout": {"type": "string", "enum": ["monthly", "at_end"]},
        "payment_type": {"type": "string", "enum": ["annuity"]},
        "eligible": {"type": "boolean", "description": "Подтверждена ли применимость кешбэка"},
        "excess_only": {"type": "boolean", "description": "Комиссия только с превышения, если это подтверждено тарифом"},
        "cashflows": {"type": "array", "description": "Подтверждённые пополнения и снятия; снятие отрицательное.",
                      "items": {"type": "object", "additionalProperties": False, "required": ["date", "amount"],
                                "properties": {"date": {"type": "string", "description": "YYYY-MM-DD"},
                                               "amount": {"type": "string", "description": "Сумма в рублях со знаком"}}}},
    })
    schemas = [{"type": "function", "function": {
        "name": name, "description": descriptions[name],
        "parameters": {"type": "object", "additionalProperties": False,
                       "required": sorted(ParameterGate.REQUIRED[name]),
                       "properties": {key: properties[key] for key in
                                      sorted(ParameterGate.REQUIRED[name] | ParameterGate.OPTIONAL[name])}},
    }} for name in TOOLS]
    if semantic:
        for schema in schemas:
            params = schema["function"]["parameters"]
            params["properties"]["argument_sources"] = {
                "type": "object", "description": "Для каждого аргумента укажи список ссылок fact:N или passage:N. scenario допустимо для явно условного предположения.",
                "additionalProperties": {"type": "array", "items": {"type": "string"}},
            }
            params["required"].append("argument_sources")
    return schemas


def call_tool(name, parameters, sources):
    ParameterGate.check(name, parameters, sources)
    with localcontext() as ctx:
        ctx.prec = 40
        return TOOLS[name](parameters, sources)
