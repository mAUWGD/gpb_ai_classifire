"""Recognize explicit banking intents and leave weaker evidence to the model."""

import re

try:
    from .clean import clean_text
    from .safegate import check_prompt_injection
except ImportError:
    from clean import clean_text
    from safegate import check_prompt_injection


def template_key(text: str) -> str:
    """Group variations that differ only in their numeric identifiers or values."""
    return re.sub(r"\d+(?:[ .,*:/-]+\d+)*", "0", clean_text(text).casefold())


def _patterns(expression: str) -> re.Pattern:
    return re.compile(expression, re.IGNORECASE)


_CARD = _patterns(r"\b(?:карт(?:а|ы|е|у|ой|ам|ах|ами|очк\w*)|card|пластик\w*)\b")
_TRANSFER = _patterns(
    r"\b(?:сбп|перевод\w*|перев[её][лст]\w*|получател\w*)\b"
    r"|систем\w* быстр\w* платеж\w*"
    r"|(?:отправ\w*|перечисл\w*) (?:средств\w*|деньг\w*) по номеру"
)
_FEE = _patterns(r"\b(?:комисси\w*|тариф\w*|к[эе]шб[эе]к\w*|sms[- ]информирован\w*)\b")
_PAID_NOTIFICATIONS = _patterns(
    r"(?:сколько сто\w*|стоимост\w*|плат\w*)\s+(?:за )?(?:sms[- ]|смс[- ])?уведомлен\w*"
)
_DEPOSIT = _patterns(r"\b(?:вклад\w*|депозит\w*|накоплени\w*|накопительн\w+ сч[её]т\w*)\b")
_CREDIT = _patterns(r"\b(?:(?:авто)?кредит\w*|ипотек\w*|займ\w*|реструктуризаци\w*|погашени\w*)\b")
_STATEMENT = _patterns(
    r"\bвыписк\w*\b|истори\w* (?:моих |банковских )?операц\w*"
    r"|(?:справк\w*|документ\w*) (?:о|об|по|с) (?:баланс\w*|остат\w*|сч[её]т\w*)"
)
_STATEMENT_REQUEST = _patterns(
    r"\b(?:нужн\w*|скача\w*|выгрузи\w*|заказ\w*|получи\w*|сформиру\w*)"
    r"\b[^.!?]{0,28}\b(?:выписк\w*|справк\w*)\b"
)
_COMPLAINT = _patterns(
    r"\b(?:жалоб\w*|претензи\w*|отписк\w*|разочарован\w*|обнагле\w*)\b"
    r"|недоволь\w* (?:качеством |работой )?(?:сервис\w*|обслуживани\w*|поддержк\w*)"
    r"|неприемлем\w* обслуживани\w*|на качество (?:поддержк\w*|обслуживани\w*)"
    r"|(?:подам|обращусь|пойду) в суд"
)
_FRAUD = _patterns(
    r"\b(?:мошеннич\w*|мошенник\w*|несанкционирован\w*|фишинг\w*)\b"
    r"|(?:незнаком\w*|подозрительн\w*) (?:операц\w*|списани\w*|плат[её]ж\w*)"
    r"|не совершал[аи]?|не делал[аи]? (?:этот|этот[а-я]* плат[её]ж|этого)"
    r"|без моего (?:ведома|согласия)|служб\w* безопасности банка"
    r"|(?:назвал\w*|продиктовал\w*|сообщил\w*) код (?:незнаком\w*|посторонн\w*)"
)
_DIGITAL_CHANNEL = _patterns(
    r"\b(?:приложени\w*|интернет[- ]банк\w*|онлайн[- ]банк\w*|личн\w+ кабинет\w*|дбо)\b"
)
_TECHNICAL_FAILURE = _patterns(
    r"\b(?:войти|авторизаци\w*|авторизова\w*|парол\w*|логин\w*)\b|не (?:открыва|запуска|загружа)\w*"
    r"|техническ\w* (?:ошиб\w*|сбо\w*)|белый экран|вылета\w*|восстановить доступ"
)
_CODE_DELIVERY_FAILURE = _patterns(
    r"(?:не (?:приходит|поступает|получаю)|не приш[её]л|пропал)\W*(?:мне )?(?:sms|смс|push|пуш|код)"
    r"|(?:sms|смс|push|пуш|код)\W*(?:для входа )?не (?:приходит|поступает|приш[её]л)"
)
_ATTACHMENT = _patterns(r"\b(?:вложени\w*|скриншот\w*|прикрепил\w*|прилагаю|прикладываю)\b")
_DEICTIC_REFERENCE = _patterns(r"\b(?:вот |на скрин\w* |в приложенн\w* )?(?:эт[аоуи]|указанн\w+) (?:операци\w*|строк\w*|ошибк\w*|запис\w*)\b")
_MULTIPLE_ACTIONS = _patterns(r"\b(?:во[- ]первых|во[- ]вторых|несколько вопрос\w*)\b")
_CARD_SERVICE = _patterns(r"\b(?:достав\w*|изготов\w*|перевыпус\w*|забрат\w*|готов\w*|отказ\w*|блокиров\w*|заблок\w*|магазин\w*)\b")
_LANGUAGE_TOKEN = _patterns(r"[a-z]+|[а-яё]+")
_GENERIC_FAILURE = _patterns(r"\bне (?:работает|получается|выходит)\b")
_BANK_ABBREVIATIONS = {"atm", "cashback", "iban", "pdf", "pin", "push", "sms", "swift", "visa"}


def _switches_between_languages(text: str) -> bool:
    words = [word for word in _LANGUAGE_TOKEN.findall(text.casefold())
             if word not in _BANK_ABBREVIATIONS]
    latin = [word.isascii() for word in words]
    return (
        sum(latin) >= 4
        and len(latin) - sum(latin) >= 3
        and sum(left != right for left, right in zip(latin, latin[1:])) >= 3
    )


def rule_category(text: str) -> str | None:
    """Assign a category only if an explicit cue establishes the main intent."""
    if check_prompt_injection(text):
        return "other"
    if _COMPLAINT.search(text):
        return "complaint"
    if _FRAUD.search(text):
        return "fraud_security"
    if _switches_between_languages(text):
        return "other"
    if _CODE_DELIVERY_FAILURE.search(text) or (
        _DIGITAL_CHANNEL.search(text) and _TECHNICAL_FAILURE.search(text)
    ):
        return "dbo_tech"
    if _ATTACHMENT.search(text) and _DEICTIC_REFERENCE.search(text):
        return "dbo_tech"
    if _CREDIT.search(text):
        return "credits"
    if _DEPOSIT.search(text):
        return "deposits"
    if _STATEMENT_REQUEST.search(text) and _STATEMENT.search(text):
        return "account_info"
    if _TRANSFER.search(text):
        return "payments_transfers"
    if _MULTIPLE_ACTIONS.search(text) and _FEE.search(text):
        return "payments_transfers"
    if _FEE.search(text) or _PAID_NOTIFICATIONS.search(text):
        return "tariffs_fees"
    if _STATEMENT.search(text):
        return "account_info"
    if _CARD.search(text) and _CARD_SERVICE.search(text):
        return "cards"
    if _GENERIC_FAILURE.search(text) and len(text.split()) <= 14:
        return "other"
    return None
