"""Text evidence used to separate mandatory HITL from ordinary L2 work."""

import re

_RISK_RULES = {
    "suspected_fraud": (
        r"(?:без моего (?:ведома|согласия)|не (?:совершал|покупал)[аи]?\b)"
        r"|(?:потерял[аи]?|утерял[аи]?|украли|похитили)\s+(?:мою\s+)?(?:карт(?:очк)?у|телефон|смартфон)"
        r"|(?:незнаком\w*|подозрительн\w*)\s+(?:списани\w*|операци\w*|перевод\w*)"
        r"|(?:unauthorized\s+(?:payment|transaction)|(?:lost|stolen)\s+(?:my\s+)?card)"
        r"|\b(?:card|phone)\s+(?:(?:was|is|got)\s+)?(?:lost|stolen)\b"
        r"|\b(?:карт(?:очк)?[ау]|телефон|смартфон)\s+(?:украли|похитили|потерял[аи]?|потерял[аи]?сь|пропал[аи]?(?!\s+(?:из|в)\s+приложени))\b"
        r"|\b(?:did\s+not|didn['’]t)\s+make\s+(?:(?:this|that|the)\s+)?(?:purchase|payment|transaction)\b"
    ),
    "complaint_or_legal": (
        r"\b(?:жалоб\w*|претензи\w*|угрожаю\w*|судебн\w*|иск\b|исков\w+ заявлени\w*|complaint|lawsuit)"
        r"|(?:подам|обращусь|пойду)\s+в\s+суд\b|\bsue\s+the\s+bank\b"
        r"|\b(?:обращени\w*|жалоб\w*)\b[^.!?;]{0,30}\b(?:регулятор\w*|центробанк\w*)\b"
    ),
    "financial_hardship": (
        r"\b(?:реструктуризаци\w*|кредитн\w+\s+каникул\w*|нечем\s+платить|"
        r"(?:финансов\w+|жизненн\w+)\s+трудност\w*|loan restructuring)\b"
        r"|\b(?:пауз\w*|отсроч\w*|перерыв\w*)\s+(?:в\s+)?(?:взнос\w*|плат[её]ж\w*|погашени\w*)\b[^.!?;]{0,45}\b(?:кредит\w*|займ\w*|за[её]м\w*)\b"
    ),
}
_RISK_PATTERNS = {name: re.compile(pattern, re.IGNORECASE) for name, pattern in _RISK_RULES.items()}
_FRAUD_KEYWORD = re.compile(r"\b(?:мошенни\w*|фишинг\w*|несанкционирован\w*|fraud|scam)\b", re.I)

KNOWLEDGE_RISKS = {
    "unauthorized_transactions": "suspected_fraud",
    "social_engineering": "suspected_fraud",
    "lost_card_or_phone": "suspected_fraud",
    "legal_regulatory_complaint": "complaint_or_legal",
    "loan_restructuring": "financial_hardship",
    "credit_holidays": "financial_hardship",
}
_TOPIC_COMMANDS = {
    "card_unblocking": re.compile(r"\b(?:разблокируйте|снимите\s+(?:блокировк\w*|ограничени\w*))\b", re.I),
    "autopay": re.compile(r"\b(?:подключите|включите|настройте|отключите|выключите|отмените|создайте)\b", re.I),
    "card_subscriptions": re.compile(r"\b(?:подключите|отключите|отмените|выключите|закройте|прекратите)\b", re.I),
    "device_phone_change": re.compile(r"\b(?:поменяйте|измените|обновите|привяжите|перепривяжите|замените)\b", re.I),
    "loan_payment_reschedule": re.compile(r"\b(?:перенесите|сдвиньте|смените|измените|поменяйте|установите)\b", re.I),
    "chargeback": re.compile(r"\b(?:подайте|оформите|инициируйте|оспорьте|верните|начните)\b", re.I),
}

_DIRECT_COMMANDS = tuple(re.compile(
    rf"(?:^|[.!?;]\s*)(?:(?:пожалуйста|прошу|а еще|а ещё|и)[,:]?\s+|"
    rf"(?:с|со)\s+(?:моего\s+)?сч[её]та,\s+|"
    rf"(?:на|по)\s+(?:(?:моей|своей|этой|мо[её]м|сво[её]м)\s+)?(?:карт(?:очк)?е|сч[её]те),?\s+)*"
    rf"(?:{verb})\b[^.!?;]{{0,72}}\b(?:{target})\b", re.I,
) for verb, target in (
    (r"откройте|заведите|оформите|закройте|прекратите|прервите|расторгните", r"вклад\w*|депозит\w*|договор\w* по карт\w*|карточн\w+ сч[её]т\w*"),
    (r"разместите|положите|внесите", r"(?:на|во?)\s+(?:\w+\s+){0,2}(?:вклад\w*|депозит\w*)"),
    (r"пополните|снимите", r"вклад\w*|депозит\w*|накопительн\w+ сч[её]т\w*"),
    (r"закройте|заблокируйте|разблокируйте|перевыпустите|замените|аннулируйте", r"карт(?:очк)?[ауые]|кредитк\w*|пластик\w*"),
    (r"поставьте|снимите|уберите", r"блокировк\w+\b[^.!?;]{0,24}\bкарт\w*"),
    (r"поднимите|увеличьте|уменьшите|снизьте|измените|поменяйте|выставьте|установите|задайте",
     r"лимит\w*|(?:предел\w*|ограничени\w*) (?:на |для )?(?:\w+ )?(?:перевод\w*|оплат\w*|сняти\w*|покупк\w*|выдач\w+)"),
    (r"остановите|отмените|верните|переведите|отправьте", r"перевод\w*|плат[её]ж\w*|деньги|средства"),
    (r"оплатите|перечислите|спишите|погасите", r"сч[её]т\w*|деньги|средства|жкх|квитанци\w*|долг\w*|за[её]м\w*|кредит\w*|штраф\w*|налог\w*|коммунальн\w+ услуг\w*"),
    (r"выключите|отключите|уберите|снимите|отмените", r"(?:провер\w*|подтверждени\w*)[^.!?;]{0,48}(?:интернет|онлайн|покуп\w*|операци\w*)|3[ -]?d[ -]?secure"),
    (r"привяжите|перепривяжите|поменяйте|замените|измените|установите", r"номер\w* телефона|телефонн\w+ номер\w*"),
    (r"перенесите|сдвиньте|смените|измените|поменяйте|установите", r"(?:дат\w*|день)\s+(?:\w+\s+){0,2}(?:плат[её]ж\w*|взнос\w*|списани\w*)"),
    (r"отключите|выключите|отмените|прекратите|остановите|подключите|настройте", r"авто[ -]?плат[её]ж\w*|подписк\w*|(?:регулярн\w*|автоматическ\w*) списани\w*"),
    (r"инициируйте|начните|оформите|подайте|оспорьте", r"чарджб[еэ]к\w*|chargeback|оспаривани\w*|карточн\w* (?:плат[её]ж\w*|операци\w*)"),
))

_CREDIT_CONTEXT = re.compile(r"\b(?:кредит\w*|за[её]м\w*|займ\w*|долг\w*|ипотек\w*)\b", re.I)
_HARDSHIP_CONTEXT = re.compile(
    r"\b(?:не\s+(?:потян\w*|осил\w*|справл\w*|хвата\w*)|"
    r"(?:доход|заработок|зарплат\w*)\s+(?:упал\w*|сократ\w*|сниз\w*)|после\s+(?:увольнени\w*|сокращени\w*))\b", re.I,
)
_CREDIT_RELIEF = re.compile(
    r"\b(?:график\w*|взнос\w*|ежемесячн\w*|плат[её]ж\w*|погашени\w*|пересмотр\w*|изменени\w+ услови\w*)\b", re.I,
)
_CANNOT_REPAY = re.compile(
    r"\bне могу\s+(?:погаша\w*|вносить\s+(?:плат[её]ж|взнос)\w*|платить\b(?!\s+(?:(?:этой|моей|своей|кредитной)\s+)?картой))", re.I,
)

_FRAUD_REPORT = re.compile(
    r"\bне\s+мо[яйёе]\s+(?:покупк\w*|плат[её]ж\w*|списани\w*)"
    r"|\b(?:покупк\w*|операци\w*|плат[её]ж\w*)\b[^.!?;]{0,30}\b(?:делал\w*|совершил\w*|оплатил\w*)\s+кто-то\s+другой\b"
    r"|\bсогласия\s+на\s+(?:это|\w+\s+(?:операци\w*|списани\w*))\s+не\s+давал\w*"
    r"|\b(?:украли|похитили|потерял\w*)\b[^.!?;]{0,25}\b(?:смартфон\w*|телефон\w*|карт[ауые]|кошел[её]к)\b"
    r"|\b(?:кошел[её]к|смартфон\w*)\b[^.!?;]{0,45}\b(?:пропал\w*|украден\w*)\b"
    r"|\bкарт[ауые]\b[^.!?;]{0,15}\bукраден\w*\b"
    r"|\b(?:позвонил\w*|назвал\w*|назвавш\w*|представил\w*|представивш\w*|звонил\w*)\b[^.!?;]{0,90}"
    r"\b(?:просил\w*|попросил\w*|уговарива\w*)\b[^.!?;]{0,50}\b(?:код\w*|одноразов\w*|сч[её]т\w*)\b", re.I,
)
_DISCLOSED_ACCESS_FACTOR = re.compile(
    r"(?<!не )\b(?:сообщил[аи]?|назвал[аи]?|продиктовал[аи]?|"
    r"передал[аи]?|переслал[аи]?|отправил[аи]?|пересказал[аи]?|показал[аи]?)\b"
    r"[^.!?;]{0,65}\b(?:код\w*|парол[ьяюеи]\w*|(?:цифр\w*|числ\w*|комбинаци\w*)\s+"
    r"(?:из|для|с)\s+(?:смс|sms|пуш\w*|push|уведомлени\w*|сообщени\w*|вход\w*))\b", re.I,
)
_CLAIMED_REPRESENTATIVE = re.compile(
    r"\b(?:консультант\w*|техподдержк\w*|сотрудни(?:к|ц)\w*|служб\w+\s+(?:поддержк\w*|безопасност\w*)|"
    r"(?:работник\w*|представител\w*|оператор\w*)\s+банк\w*|якобы\s+из\s+банк\w*)\b", re.I,
)
_REMOTE_CONTACT = re.compile(
    r"\b(?:звонящ\w*|позвонил\w*|звонил\w*|звонит\w*|собеседни\w*|на линии|"
    r"в (?:чате|мессенджер\w*)|по телефон\w*|представля\w*|представил\w*)\b", re.I,
)
_AUTHENTICATION_FACTOR = re.compile(
    r"\b(?:парол[ьяюеи]\w*|одноразов\w*|(?:код\w*|цифр\w*|комбинаци\w*)\b[^.!?;]{0,40}"
    r"\b(?:смс|sms|push|пуш\w*|уведомлени\w*|вход\w*|авторизаци\w*|подтверждени\w*))\b", re.I,
)
_EXTERNAL_RECIPIENT = re.compile(r"\b(?:ему|ей|им|собеседник\w*|незнаком\w*|посторонн\w*|человек\w*)\b", re.I)
_FOREIGN_ACCESS = re.compile(
    r"(?<!не )\b(?:заметил\w*|обнаружил\w*|увидел\w*|вижу|появил\w*)\b[^.!?;]{0,80}"
    r"(?:\b(?:чуж\w*|неизвестн\w*|незнаком\w*)\s+(?:вход\w*|сеанс\w*)\b"
    r"|\b(?:вход\w*|сеанс\w*)\b[^.!?;]{0,45}\b(?:чуж\w*|неизвестн\w*|незнаком\w*)\b)", re.I,
)
_PRESSURED_TRANSFER = re.compile(
    r"\b(?:настаива\w*|уговарива\w*|убежда\w*|заставля\w*|вел(?:ит|ел\w*)|"
    r"требу\w*|просит\w*)\b[^.!?;]{0,90}\b"
    r"(?:переве(?:сти|[лд]\w*)|перевод\w*|перечисл\w*|перегна\w*|перекин\w*|"
    r"скин\w*|отправ\w*|вывести|вывел\w*)\b[^.!?;]{0,70}\b"
    r"(?:деньг\w*|средств\w*|остат\w*|накоплени\w*|реквизит\w*|сч[её]т\w*)\b", re.I,
)
_REPEATED_CHARGE = re.compile(
    r"\b(?:списа\w*|удержа\w*|плат[её]ж\w*|оплат\w*)\b[^.!?;]{0,40}\b(?:дважды|два раза|повторно)\b"
    r"|\b(?:дважды|повторно)\s+(?:списа\w*|удержа\w*)\b"
    r"|\b(?:двойн\w*|лишн\w*|втор\w*)\s+списани\w*\b", re.I,
)
_DISPUTE_REQUEST = re.compile(
    r"\b(?:заявляю спор|оспорьте|прошу (?:проверить|разобраться|оспорить)|"
    r"проверьте|проведите проверку|отмените|верните)\b", re.I,
)
_PREVENTION = re.compile(
    r"^(?:подскажите[,:]?\s+)?(?:как\s+(?:не стать|избежать|защит\w*|распознать)|"
    r"какие меры\b|как проверить имя получателя)\b[^.!?;]*[.!?]*$", re.I,
)
_COMPLAINT_GUIDANCE = re.compile(
    r"^(?:подскажите[,:]?\s+)?(?:куда|где|кому|как|есть ли|в каком (?:порядке|разделе|канале))\s+"
    r"(?:подать|оставить|написать|направить|оформить|(?:найти\s+)?форм\w*)\b"
    r"[^.!?;]{0,35}\b(?:жалоб\w*|претензи\w*)\b[^.!?;]*[.!?]*$", re.I,
)
_BANK_PRODUCT = re.compile(
    r"\b(?:банк\w*|карт\w*|депозит\w*|вклад\w*|сч[её]т\w*|кредит\w*|за[её]м\w*|займ\w*|"
    r"ипотек\w*|перевод\w*|плат[её]ж\w*|списани\w*|банкомат\w*|сбп|к[еэ]шб[еэ]к\w*)\b", re.I,
)
_INFORMATION_QUESTION = re.compile(
    r"\?|\b(?:как|когда|где|куда|от чего|для чего|почему|сколько|как[ои]\w*|"
    r"можно ли|нужно ли|есть ли|что (?:означает|нужно|делать)|объясните|поясните|расскажите|назовите|сравните)\b", re.I,
)
_DIGITAL_BANK_CONTEXT = re.compile(
    r"\bприложени\w*\b[^.!?;]{0,100}\b(?:биометри\w*|парол[ьяюе]|вход\w*)\b"
    r"|\b(?:биометри\w*|парол[ьяюе]|вход\w*)\b[^.!?;]{0,100}\bприложени\w*\b", re.I,
)

_ATTACHMENT_DEPENDENCY = re.compile(
    r"\b(?:вопрос|подробности|детали|описани\w*|ошибка|сумма)\s+"
    r"(?:указан\w*\s+)?(?:во вложени\w*|на скриншот\w*)"
    r"|\b(?:смотрите|посмотрите|см\.)\s+(?:во вложени\w*|вложени\w*|скриншот\w*)",
    re.IGNORECASE,
)
_UNSPECIFIED_FAILURE = re.compile(
    r"(?:(?:у меня|ничего|что-то)\s+)?не\s+(?:работает|получается|выходит)"
)
_CLARIFICATION_FILLER = {
    "здравствуйте", "добрый день", "доброе утро", "добрый вечер", "привет",
    "помогите", "пожалуйста", "помогите пожалуйста", "очень нужно", "срочно", "очень срочно",
}

def _reports_fraud(text: str) -> bool:
    disclosed = _DISCLOSED_ACCESS_FACTOR.search(text)
    remote = _REMOTE_CONTACT.search(text)
    return bool(
        _FRAUD_REPORT.search(text)
        or _FOREIGN_ACCESS.search(text)
        or (disclosed and (_CLAIMED_REPRESENTATIVE.search(text) or
                           remote and _EXTERNAL_RECIPIENT.search(text) and _AUTHENTICATION_FACTOR.search(text)))
        or (remote and _PRESSURED_TRANSFER.search(text))
    )


def text_risk(text: str) -> str | None:
    """Match documented risk types. The sources define no amount cutoff."""
    if _reports_fraud(text):
        return "suspected_fraud"
    if _FRAUD_KEYWORD.search(text) and not is_fraud_prevention_question(text):
        return "suspected_fraud"
    if _REPEATED_CHARGE.search(text) and _DISPUTE_REQUEST.search(text):
        return "disputed_duplicate_debit"
    if has_hardship_context(text):
        return "financial_hardship"
    for reason, pattern in _RISK_PATTERNS.items():
        match = pattern.search(text)
        if not match:
            continue
        if reason == "complaint_or_legal" and is_complaint_guidance(text) and not re.search(
            r"\b(?:суд\w*|иск\w*|регулятор\w*|центробанк\w*|угрож\w*)\b", text, re.I,
        ):
            continue
        return reason
    return None


def depends_on_attachment(text: str) -> bool:
    return bool(_ATTACHMENT_DEPENDENCY.search(text))


def is_unspecified_failure(text: str) -> bool:
    """Recognize an omitted topic only when every clause is generic."""
    clauses = [clause.strip() for clause in re.split(r"[.!?,;…]+", text.casefold()) if clause.strip()]
    failures = [clause for clause in clauses if _UNSPECIFIED_FAILURE.fullmatch(clause)]
    return bool(failures) and all(clause in _CLARIFICATION_FILLER or clause in failures for clause in clauses)


def is_topic_operation(text: str, subcategory: str | None) -> bool:
    """Catch explicit changes in KB topics beyond the intent model vocabulary."""
    pattern = _TOPIC_COMMANDS.get(subcategory)
    return bool(pattern and pattern.search(text))


def is_direct_financial_command(text: str) -> bool:
    return any(pattern.search(text) for pattern in _DIRECT_COMMANDS)


def has_hardship_context(text: str) -> bool:
    return bool(_CREDIT_CONTEXT.search(text) and (
        _CANNOT_REPAY.search(text) or _HARDSHIP_CONTEXT.search(text) and _CREDIT_RELIEF.search(text)
    ))


def is_fraud_prevention_question(text: str) -> bool:
    return bool(_PREVENTION.fullmatch(text.strip()) and not _reports_fraud(text)
                and not _RISK_PATTERNS["suspected_fraud"].search(text))


def is_complaint_guidance(text: str) -> bool:
    return bool(_COMPLAINT_GUIDANCE.fullmatch(text.strip()))


def is_banking_information_question(text: str) -> bool:
    return bool(is_information_question(text) and (_BANK_PRODUCT.search(text) or _DIGITAL_BANK_CONTEXT.search(text)))


def is_information_question(text: str) -> bool:
    return bool(_INFORMATION_QUESTION.search(text))
