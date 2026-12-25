"""Extract explicit values for routing and operator review."""

import re
from datetime import date, datetime
from decimal import Decimal
from routing.safegate import redact_pii


_PREFIX = r"₽|€|\$|rub\b|usd\b|eur\b"
_SUFFIX = r"₽|€|\$|руб(?:\.|л\w*)?|rub|usd|eur|доллар\w*|евро"
_AMOUNT = re.compile(
    rf"(?<![\w.,+\-])(?:(?P<prefix>{_PREFIX})\s*)?"
    r"(?P<number>\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d{1,12})(?P<fraction>[.,]\d{1,2})?"
    r"(?:\s*(?P<scale>тыс(?:яч\w*)?\.?|млн\.?|миллион\w*))?"
    rf"(?(prefix)(?![\w.,]\d|\w)|\s*(?P<suffix>{_SUFFIX})(?!\w))",
    re.IGNORECASE,
)
_MONTHS = dict(zip("января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(), range(1, 13)))
_DATE = re.compile(
    rf"(?<![\d./-])(?:\d{{4}}[-/]\d{{2}}[-/]\d{{2}}|\d{{1,2}}\.\d{{1,2}}\.(?:\d{{4}}|\d{{2}})|"
    rf"(?P<day>\d{{1,2}})\s+(?P<month>{'|'.join(_MONTHS)})\s+(?P<year>\d{{4}}))(?!\d|[./-]\d)",
    re.IGNORECASE,
)
_PRODUCT_TAIL = re.compile(
    r"\b(?P<kind>карт\w*|кредитк\w*|сч[её]т\w*)\s*(?:№\s*)?"
    r"(?:\d{1,12}[*•●×]+\s*|[*•●×]+\s*|[,–—:]?\s*последн\w+\s+(?:четыре|4)\s+цифр\w*\s*[:–—]?\s*)"
    r"(?P<tail>\d{4})(?!\w)", re.IGNORECASE,
)
_BARE_INVESTMENT = re.compile(
    r"\b(?:вложить|инвестировать|разместить|положить)\s+(?:сумму\s+)?"
    r"(?:не\s+(?:\d{1,3}(?:[ \u00a0\u202f]\d{3}){1,3}|\d{1,12})\s*,?\s*а\s+)?"
    r"(?P<number>\d{1,3}(?:[ \u00a0\u202f]\d{3}){1,3}|\d{1,12})(?P<fraction>[.,]\d{1,2})?"
    r"(?:\s*(?P<scale>тыс(?:яч\w*)?\.?|млн\.?|миллион\w*))?"
    r"(?!\d|[.,]\d|\s+\d|\s*[*•●×])", re.I,
)


def financial_amounts(text: str) -> list[dict]:
    """Expose only amounts from explicitly financial wording after PII redaction."""
    masked = redact_pii(text)
    amounts = [item for item in extract_entities(masked).get("amounts", [])
               if 0 < item["value"] < 10**12]
    explicit_spans = [m.span() for m in _AMOUNT.finditer(masked)]
    for match in _BARE_INVESTMENT.finditer(masked):
        if any(start <= match.start("number") < end for start, end in explicit_spans):
            continue
        amount = Decimal(re.sub(r"\s", "", match["number"]) + (match["fraction"] or "").replace(",", "."))
        scale = (match["scale"] or "").casefold()
        if scale:
            amount *= 1000 if scale.startswith("тыс") else 1_000_000
        if not 0 < amount < 10**12:
            continue
        item = {"value": int(amount) if amount == amount.to_integral_value() else float(amount),
                "currency": None}
        if item not in amounts:
            amounts.append(item)
    return amounts


def _currency(value: str) -> str:
    if value in {"€", "eur", "евро"}:
        return "EUR"
    if value in {"$", "usd"} or value.startswith("доллар"):
        return "USD"
    return "RUB"


def extract_entities(text: str, operation_intent: str | None = None) -> dict:
    entities: dict = {}
    amounts = []
    for match in _AMOUNT.finditer(text):
        number = re.sub(r"\s", "", match["number"])
        amount = Decimal(number + (match["fraction"] or "").replace(",", "."))
        scale = (match["scale"] or "").casefold()
        if scale.startswith("тыс"):
            amount *= 1000
        elif scale:
            amount *= 1_000_000
        value = int(amount) if amount == amount.to_integral_value() else float(amount)
        currency = match["prefix"] or match["suffix"]
        amounts.append({"value": value, "currency": _currency(currency.casefold())})
    if amounts:
        entities["amounts"] = amounts
        if len(amounts) == 1 and amounts[0]["currency"] == "RUB":
            entities["amount_rub"] = amounts[0]["value"]

    dates = []
    for match in _DATE.finditer(text):
        value = match[0]
        try:
            if match["month"]:
                parsed = date(int(match["year"]), _MONTHS[match["month"].casefold()], int(match["day"]))
            elif "." in value:
                year_format = "%Y" if len(value.rsplit(".", 1)[1]) == 4 else "%y"
                parsed = datetime.strptime(value, f"%d.%m.{year_format}").date()
            else:
                parsed = date.fromisoformat(value.replace("/", "-"))
        except ValueError:
            continue
        dates.append(parsed.isoformat())
    if dates:
        entities["dates"] = list(dict.fromkeys(dates))

    for match in _PRODUCT_TAIL.finditer(text):
        field = "account_tails" if match["kind"].casefold().startswith("сч") else "card_tails"
        tails = entities.setdefault(field, [])
        if match["tail"] not in tails:
            tails.append(match["tail"])
    if operation_intent in {"execute", "procedure"}:
        entities["operation_intent"] = operation_intent
    return entities
