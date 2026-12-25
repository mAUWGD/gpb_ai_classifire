"""Extract explicit, scenario-specific parameters and read tariff cells from the KB."""
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from agent.calculator import Calculation, ParameterError, ParameterGate, add_months, call_tool, decimal
from agent.entities import _AMOUNT, _currency, extract_entities
from agent.evidence import line_source, metadata, table_rows
from routing.knowledge_taxonomy import normalize_topic_text


@dataclass(frozen=True)
class CalculationPlan:
    tool: str
    parameters: dict
    sources: dict
    references: tuple[str, ...]

    def execute(self) -> Calculation:
        return call_tool(self.tool, self.parameters, self.sources)


class NeedParameters(ParameterError):
    pass


def calculation_facts(plan):
    """Provide factual context, without selecting a function or prescribing its argument keys."""
    labels = {
        "principal": "Начальная сумма в рублях", "annual_rate": "Годовая ставка, проценты",
        "start": "Дата начала периода", "end": "Дата окончания периода",
        "cashflows": "Изменения остатка по датам (снятия отрицательные)", "minimum_balance": "Неснижаемый остаток",
        "payout": "Порядок выплаты процентов (monthly — ежемесячно, at_end — в конце срока)",
        "months": "Срок кредита в месяцах", "payment_type": "Тип платежей (annuity — аннуитет)",
        "amount": "Сумма перевода или подходящих покупок в рублях", "rate": "Ставка комиссии или кешбэка в процентах",
        "minimum_fee": "Минимальная комиссия", "maximum_fee": "Максимальная комиссия",
        "free_remaining": "Остаток бесплатного лимита", "maximum_transfer": "Лимит одного перевода",
        "monthly_cap": "Месячный лимит кешбэка", "already_earned": "Уже начисленные бонусы",
        "eligible": "Подтверждена применимость кешбэка", "excess_only": "Комиссия только с превышения",
    }
    return [{"description": labels[key], "value": value, "sources": plan.sources[key]}
            for key, value in plan.parameters.items()]


def checked_tool_arguments(name, arguments, plan):
    """Check the model's actual values against independently extracted facts.

    Never substitute the verifier's values for arguments chosen by the model.
    """
    if name != plan.tool or not isinstance(arguments, dict):
        raise ParameterError("Инструмент не соответствует подтверждённому сценарию")
    optional_defaults = {"cashflows": [], "minimum_balance": "0", "minimum_fee": "0",
                         "maximum_fee": "1000000000000", "free_remaining": "0",
                         "maximum_transfer": "1000000000000"}
    expected = plan.parameters
    if not ParameterGate.REQUIRED[name] <= arguments.keys() <= expected.keys():
        raise ParameterError("Неполный или неподтверждённый набор аргументов инструмента")

    def checked(value, reference, key):
        if isinstance(reference, bool):
            if type(value) is not bool or value != reference:
                raise ParameterError(f"Аргумент {key} не подтверждён")
            return value
        if isinstance(reference, list):
            if not isinstance(value, list) or len(value) != len(reference):
                raise ParameterError(f"Аргумент {key} не подтверждён")
            return [checked(v, r, key) for v, r in zip(value, reference)]
        if isinstance(reference, dict):
            if not isinstance(value, dict) or set(value) != set(reference):
                raise ParameterError(f"Аргумент {key} не подтверждён")
            return {k: checked(value[k], v, k) for k, v in reference.items()}
        if isinstance(reference, str) and re.fullmatch(r"-?\d+(?:\.\d+)?", reference):
            try:
                if type(value) not in (int, str, Decimal) or len(str(value)) > 64:
                    raise ValueError
                number = Decimal(value)
                if not number.is_finite() or number != Decimal(reference):
                    raise ValueError
                return str(number)
            except (ValueError, ArithmeticError):
                raise ParameterError(f"Аргумент {key} не совпадает с подтверждённым значением") from None
        if type(value) != type(reference) or value != reference:
            raise ParameterError(f"Аргумент {key} не подтверждён")
        return value

    for key in expected.keys() - arguments.keys():
        if key not in optional_defaults or expected[key] != optional_defaults[key]:
            raise ParameterError(f"Пропущен подтверждённый аргумент {key}")
    return {key: checked(value, expected[key], key) for key, value in arguments.items()}


def _one(pattern, text):
    matches = re.findall(pattern, text)
    if len(matches) != 1:
        return None
    return matches[0]


def _number(text):
    return str(decimal(text.replace(" ", "").replace(",", "."), "значение"))


def _amounts(text):
    result = []
    for match in _AMOUNT.finditer(text):
        if _currency((match["prefix"] or match["suffix"]).casefold()) != "RUB":
            raise NeedParameters("Укажите сумму в рублях?")
        number = Decimal(re.sub(r"\s+", "", match["number"]) + (match["fraction"] or "").replace(",", "."))
        if (match["scale"] or "").startswith("тыс"):
            number *= 1000
        elif match["scale"]:
            number *= 1000000
        result.append((str(number), match.start(), match.end()))
    return result


def calculator_topic(text):
    """Conservative intent detection also recognizes incomplete explicit calculations."""
    text = normalize_topic_text(text)
    if not re.search(r"\b(?:рассчит\w*|посчит\w*|расчет\w*|сколько|како[йяуюе]\s+(?:будет|получится))\b", text):
        return None
    if re.search(r"\b(?:кешб[еэ]к|кэшб[еэ]к|бонус\w*)", text) and re.search(r"рассчит|посчит|сколько.{0,30}(?:получу|начисл|кешб|кэшб)|покуп", text):
        return "cashback_accrual"
    if re.search(r"перевод|сбп", text) and re.search(r"комисси|стоимост", text):
        return "transfer_fees"
    if re.search(r"кредит|ипотек|заем|займ", text) and re.search(r"ежемесячн|аннуитет|переплат|рассчит|посчит", text):
        if not re.search(r"досроч|задолжен|мо[её]го|мой ближайш|уже выплат", text):
            return "loan_payment_schedule"
    if re.search(r"вклад|депозит|накопительн\w* счет", text) and re.search(r"доход|заработ|процент|капитализац|рассчит|посчит|сколько получ", text):
        if not re.search(r"досроч|расторж|потеря|налог|действующ|моему вкладу", text):
            return "savings_account_terms" if "счет" in text and "накопительн" in text else "deposit_income_calculator"
    return None


def _make(tool, params, refs, from_kb=()):
    return CalculationPlan(tool, params, {key: list(refs) if key in from_kb else ["client_input"]
                                         for key in params}, tuple(dict.fromkeys(refs)))


def _reference(prefix):
    return line_source(prefix)[0]


def _period(text, months):
    pair = re.search(r"\bс\s+(\d{1,2}\.\d{1,2}\.\d{4}|\d{4}-\d{2}-\d{2})\s+по\s+"
                     r"(\d{1,2}\.\d{1,2}\.\d{4}|\d{4}-\d{2}-\d{2})", text)
    if pair:
        dates = extract_entities(pair[0]).get("dates", [])
        if len(dates) == 2:
            return dates
    dates = extract_entities(text).get("dates", [])
    if len(dates) == 2 and not re.search(r"пополн(?:ю|ение)|внесу|сниму|снятие", text):
        return dates
    if len(dates) == 1 and months:
        return [dates[0], add_months(date.fromisoformat(dates[0]), months).isoformat()]
    raise NeedParameters("Укажите дату начала и дату окончания расчётного периода (с годом)?")


def plan_calculation(text, topic):
    text = normalize_topic_text(text)
    _, effective = metadata()
    if date.today() < effective:
        raise ParameterError("Редакция базы знаний ещё не действует")
    if topic in {"transfer_fees", "cashback_accrual"}:
        # A specific historical or future tariff requires another edition.
        dates = extract_entities(text).get("dates", [])
        if any(not effective <= date.fromisoformat(day) <= date.today() for day in dates):
            raise ParameterError("Тариф на указанную дату не подтверждён")
    amounts = _amounts(text)
    rates = re.findall(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*%", text)
    months_str = _one(r"(?<!\d)(\d+)\s*(?:месяц\w*|мес\.?)\b", text)
    years_str = _one(r"(?<!\d)(\d+)\s*(?:год|года|лет)\b", text)
    months = int(months_str) if months_str else int(years_str) * 12 if years_str else None
    if topic == "transfer_fees":
        return _transfer(text, amounts)
    if topic == "cashback_accrual":
        return _cashback(text, amounts, rates)
    missing = []
    if not amounts:
        missing.append("сумму в рублях")
    if len(rates) != 1 or re.search(r"(?:до|от)\s+\d+(?:[.,]\d+)?\s*%", text):
        missing.append("точную годовую ставку в процентах")
    if topic == "loan_payment_schedule":
        if not months:
            missing.append("срок кредита в месяцах")
    else:
        try:
            _period(text, months)
        except NeedParameters:
            missing.append("даты начала и окончания с годом")
        if topic == "deposit_income_calculator" and not re.search(r"капитализац|в конце срока|выплат\w* ежемесячно|ежемесячн\w* выплат", text):
            missing.append("способ выплаты процентов (капитализация, ежемесячно или в конце срока)")
    if missing:
        raise NeedParameters("Укажите для расчёта " + ", ".join(missing) + "?")
    rate = _number(rates[0])
    if topic == "loan_payment_schedule":
        if len(amounts) != 1 or not months or re.search(r"доплат|страхов|комисси|досроч|дифференц", text):
            raise NeedParameters("Укажите сумму кредита, срок в месяцах и подтвердите расчёт аннуитетных платежей без дополнительных расходов?")
        refs = (_reference("Погашение производится ежемесячными аннуитетными"),
                _reference("Ставка определяется индивидуально"))
        return _make("calculate_loan_payment", dict(principal=amounts[0][0], annual_rate=rate,
                     months=str(months), payment_type="annuity"), refs, ("payment_type",))
    start, end = _period(text, months)
    principal = amounts[0][0]
    flows = []
    # A flow must have a signed direction and its own explicit day. Ambiguous
    # additional amounts are never guessed as a top-up or withdrawal.
    if len(amounts) > 1:
        flow_pattern = r"(?:пополн(?:ю|ение)|внесу|сниму|снятие)\b"
        for value, pos, stop in amounts[1:]:
            before = text[max(0, pos - 80):pos]
            if re.search(r"неснижаем\w+ остаток\s*$", before):
                continue
            action = list(re.finditer(flow_pattern, before))
            if not action:
                raise NeedParameters("Укажите сумму, дату и вид каждого пополнения или снятия?")
            tail = before[action[-1].start():] + text[stop:stop + 35]
            dates = extract_entities(tail).get("dates", [])
            if len(dates) != 1:
                raise NeedParameters("Укажите точную дату каждого пополнения или снятия?")
            negative = action[-1][0].startswith(("сним", "снят"))
            flows.append({"date": dates[0], "amount": str(-Decimal(value)) if negative else value})
    params = dict(principal=principal, annual_rate=rate, start=start, end=end, cashflows=flows)
    refs = [_reference("- Проценты начисляются за фактическое количество дней")]
    if topic == "savings_account_terms":
        refs += [_reference("Накопительный счёт — бессрочный продукт без фиксированного срока")]
        cap_ref, cap_row = line_source("| Ставка | до ")
        upper = re.search(r"до\s+([\d.,]+)%", cap_row)
        if upper and Decimal(rate) > Decimal(_number(upper[1])):
            raise ParameterError("Заданная ставка превышает опубликованную границу накопительного счёта")
        refs.append(cap_ref)
        return _make("calculate_savings_income", params, refs)
    refs += [_reference("Способ выплаты процентов выбирается"), _reference("Точная ставка зависит")]
    if flows:
        # A hypothetical scenario is allowed only with explicit permissions and
        # the user's contract minimum. Named products also have documented limits.
        if not re.search(r"пополнени\w* (?:разрешен|доступн)|сняти\w* (?:разрешен|доступн)", text):
            raise NeedParameters("Разрешены ли пополнение и частичное снятие по вашему договору?")
        if any(Decimal(flow["amount"]) > 0 for flow in flows) and not re.search(r"пополнени\w* (?:разрешен|доступн)", text):
            raise NeedParameters("Разрешены ли пополнения в указанные даты по условиям договора?")
        if any(Decimal(flow["amount"]) < 0 for flow in flows):
            if not re.search(r"сняти\w* (?:разрешен|доступн)", text):
                raise NeedParameters("Разрешено ли частичное снятие по договору?")
            minimum = re.search(r"неснижаем\w+ остаток\s+(\d+(?:[ ]\d{3})*(?:[.,]\d+)?)\s*₽", text)
            if not minimum:
                raise NeedParameters("Какой неснижаемый остаток указан в условиях вклада?")
            params["minimum_balance"] = _number(minimum[1])
        refs += [_reference("- Пополнение доступно по вкладам"), _reference("- Частичное снятие допускается")]
    for row, ref in table_rows("| Вклад | Срок | Ставка, годовых | Пополнение | Снятие |"):
        product = normalize_topic_text(row["Вклад"].strip("«»"))
        if product not in text:
            continue
        # Published maxima and term ranges are guardrails, not a quoted rate.
        upper = re.search(r"до\s+([\d.,]+)%", row["Ставка, годовых"])
        if upper and Decimal(rate) > Decimal(_number(upper[1])):
            raise ParameterError("Заданная ставка выше документированного максимума по выбранному вкладу")
        term = re.search(r"(\d+)[–-](\d+)", row["Срок"])
        if term:
            start_day, end_day = date.fromisoformat(start), date.fromisoformat(end)
            if not add_months(start_day, int(term[1])) <= end_day <= add_months(start_day, int(term[2])):
                raise ParameterError("Срок не соответствует выбранному вкладу")
        if (row["Пополнение"] == "Нет" and any(Decimal(f["amount"]) > 0 for f in flows)
                or row["Снятие"].startswith("Нет") and any(Decimal(f["amount"]) < 0 for f in flows)):
            raise ParameterError("Изменения остатка не разрешены условиями выбранного вклада")
        refs.append(ref)
    if re.search(r"без капитализац", text):
        params["payout"] = "monthly" if "ежемесячно" in text else "at_end"
        refs.append(_reference("В конце срока:"))
        return _make("calculate_deposit_income", params, refs)
    if "капитализац" in text and not re.search(r"ежедневн|ежегодн|ежекварт", text):
        refs.append(_reference("Капитализация: проценты"))
        return _make("calculate_capitalization", params, refs)
    if re.search(r"в конце срока|ежемесячн\w*\s+выплат|выплат\w* ежемесячно", text):
        params["payout"] = "at_end" if "в конце срока" in text else "monthly"
        return _make("calculate_deposit_income", params, refs)
    raise NeedParameters("Проценты капитализируются ежемесячно, выплачиваются отдельно ежемесячно или в конце срока?")


def _transfer(text, amounts):
    if re.search(r"сбп|систем\w+ быстр", text):
        free = re.search(r"(?:остаток бесплатного лимита|бесплатный остаток)\s+(\d+(?:[ ]\d{3})*(?:[.,]\d+)?)\s*₽", text)
        if not free or len(amounts) != 2 or amounts[1][0] != _number(free[1]):
            raise NeedParameters("Какой остаток бесплатного лимита СБП в рублях?")
        # Find SBP cells by original row anchors.
        tariff_ref, tariff = line_source("| Комиссия | 0 ₽ в пределах лимита")
        limit_ref, limit = line_source("| Лимит на один перевод |")
        free_ref, monthly = line_source("| Бесплатный лимит в месяц |")
        maximum = _number(re.search(r"([\d ]+) ₽", limit.split("|")[2])[1])
        cap = _number(re.search(r"макс\. ([\d ]+) ₽", tariff)[1])
        rate = _number(re.search(r"([\d.,]+)%", tariff)[1])
        free_remaining = _number(free[1])
        if Decimal(free_remaining) > Decimal(_number(re.search(r"([\d ]+) ₽", monthly.split("|")[2])[1])):
            raise ParameterError("Остаток бесплатного лимита превышает документированный лимит")
        if Decimal(amounts[0][0]) > Decimal(free_remaining) > 0:
            raise NeedParameters("Тариф подтверждает комиссию после исчерпания лимита. Уточните, начисляется ли она только на сумму превышения?")
        params = dict(amount=amounts[0][0], rate=rate, maximum_fee=cap, maximum_transfer=maximum,
                      free_remaining=free_remaining)
        return _make("calculate_transfer_fee", params, (tariff_ref, limit_ref, free_ref),
                     ("rate", "maximum_fee", "maximum_transfer"))
    if len(amounts) != 1:
        raise NeedParameters("Укажите сумму одного перевода в рублях?")
    types = (
        (r"между сво\w+ счет|между сво\w+ карт", "Между своими счетами/картами в Банке"),
        (r"другому клиенту банк", "Другому клиенту Банка"),
        (r"по реквизитам.{0,30}друг\w+ банк", "По реквизитам в другой банк"),
        (r"с карты на карту.{0,30}друг\w+ банк", "С карты на карту другого банка"),
    )
    suitable = [name for pattern, name in types if re.search(pattern, text)]
    if len(suitable) != 1:
        raise NeedParameters("Какой вид перевода вы хотите рассчитать: внутри банка, по реквизитам или с карты на карту другого банка?")
    rows = dict((row["Тип перевода"], (row["Комиссия"], ref))
                for row, ref in table_rows("| Тип перевода | Комиссия | Срок зачисления |"))
    tariff, ref = rows[suitable[0]]
    tariff = tariff.replace("\u00a0", " ")
    rate = "0" if tariff == "0 ₽" else _number(re.search(r"([\d.,]+)%", tariff)[1])
    minimum = re.search(r"мин\. ([\d ]+) ₽", tariff)
    maximum = re.search(r"макс\. ([\d ]+) ₽", tariff)
    params = {"amount": amounts[0][0], "rate": rate, "minimum_fee": _number(minimum[1]) if minimum else "0",
              "maximum_fee": _number(maximum[1]) if maximum else "1000000000000"}
    return _make("calculate_transfer_fee", params, [ref], ("rate", "minimum_fee", "maximum_fee"))


def _cashback(text, amounts, rates):
    if re.search(r"\b(?:жкх|лотере\w*|квазиденеж\w*|сняти\w+\s+наличн\w*|перевод\w*)\b", text):
        raise ParameterError("Указанная операция может входить в исключения программы кешбэка")
    if len(amounts) != 2 or len(rates) != 1 or not re.search(r"подходящ\w+ покуп|учитываем\w+ покуп", text):
        raise NeedParameters("Укажите сумму подходящих для кешбэка покупок, точную ставку, карту (Стандарт или Премиум) и уже начисленные за месяц бонусы в рублях?")
    product = "Стандарт" if "стандарт" in text else "Премиум" if "премиум" in text else None
    if not product or ("стандарт" in text and "премиум" in text):
        raise NeedParameters("По какой карте считать кешбэк — Стандарт или Премиум?")
    cap_line, cap = line_source("- Максимальная сумма кэшбэка за месяц")
    rate_line, _ = line_source("- Базовая ставка кэшбэка")
    special_rate_line, _ = line_source("- Повышенные категории")
    exclusions, _ = line_source("- Кэшбэк не начисляется")
    limits = re.findall(r"([\d ]+) ₽", cap)
    if len(limits) != 2 or Decimal(_number(rates[0])) > 5:
        raise ParameterError("Ставка или лимит не подтверждены")
    if not re.search(r"начислен|начислил|получен|получил", text[amounts[0][2]:amounts[1][1]]):
        raise NeedParameters("Сколько бонусов уже начислено в этом месяце?")
    params = dict(amount=amounts[0][0], rate=_number(rates[0]), monthly_cap=_number(limits[product == "Премиум"]),
                  already_earned=amounts[1][0], eligible=True)
    if not re.search(r"повышенн\w+ категори", text) and Decimal(params["rate"]) > (1 if product == "Стандарт" else 3):
        raise NeedParameters("Подтвердите, что указанная ставка относится к выбранной повышенной категории?")
    return _make("calculate_cashback", params, [cap_line, exclusions, rate_line, special_rate_line], ("monthly_cap",))
