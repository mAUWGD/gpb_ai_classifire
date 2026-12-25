"""Scope and source anchors for complete read-only answers."""

import re
from dataclasses import dataclass

from routing.information_intent import information_intent
from routing.knowledge_taxonomy import normalize_topic_text


@dataclass(frozen=True)
class Excerpt:
    section: str
    starts_with: str
    ends_with: str | None = None
    faq: bool = False
    table_column: str | None = None


@dataclass(frozen=True)
class PublicGuide:
    topic: str
    search_text: str
    excerpts: tuple[Excerpt, ...]
    answer: str | None = None


PUBLIC_GUIDES = {
    "history_export": PublicGuide("account_statement", "Просмотр истории и возможность выгрузки на демосайте", (
        Excerpt("6.5", "- История операций:"),
        Excerpt("8", "- Как заказать выписку по счёту?", faq=True),
    )),
    "loan_catalog": PublicGuide("loan_rates", "Кредитные продукты банка", (
        Excerpt("4.1", "| Продукт | Сумма | Срок |", table_column="Продукт"),
    )),
    "balance_navigation": PublicGuide("digital_channels", "Где посмотреть баланс карты или счёта", (
        Excerpt("6.5", "Чтобы посмотреть баланс карты"),
    )),
    "sbp_limits": PublicGuide("transfer_security_limits", "Общие лимиты СБП в сутки и в месяц", (
        Excerpt("8", "- Какой лимит на переводы по СБП?", faq=True),
        Excerpt("5.2", "| Операция | Лимит по умолчанию |", "| Один перевод по СБП |"),
    )),
    "transfer_limit_setup": PublicGuide("transfer_security_limits", "Как самому повысить лимит на переводы", (
        Excerpt("6.5", "- Изменение лимитов, блокировка и разблокировка карт"),
    )),
    "card_reissue_time": PublicGuide("card_reissue", "Сколько обычно изготавливается и доставляется карта после перевыпуска", (
        Excerpt("8", "- Сколько изготавливается новая карта?", faq=True),
        Excerpt("6.8", "Чат поддержки доступен на демосайте"),
    )),
    "card_courier": PublicGuide("card_delivery", "Можно ли получить пластиковую карту курьером домой", (
        Excerpt("2.1", "- С доставкой курьером по адресу клиента"),
    )),
    "deposit_insurance": PublicGuide("deposit_insurance", "Государственное страхование денег на банковском вкладе", (
        Excerpt("3.1", "Страхование вкладов: денежные средства"),
    )),
}
GUIDE_TOPICS = frozenset(guide.topic for guide in PUBLIC_GUIDES.values())

_TRANSFER = re.compile(r"перевод|отправк\w+ денег|\bсбп\b|систем\w+ быстр\w+ платеж")
_SBP = re.compile(r"\bсбп\b|систем\w+ быстр\w+ платеж")
_PERSONAL_LIMIT = re.compile(r"\b(?:у меня|(?:мой|моего|моему|текущ\w+|личн\w+)\s+(?:суточн\w+\s+)?лимит|по моему счету|остаток лимита)\b")
_TRANSFER_CASE = re.compile(r"платеж\s+сегодня|списал\w*|деньги\s+не\s+дошли|превышен\w*|отклонен\w*|обойт\w*")
_SETUP = re.compile(r"\b(?:как|где)\s+(?:мне\s+|самостоятельно\s+)?(?:поднят|повыс|увелич|измен|настро)\w*.{0,32}\bлим[иi][тt]\w*")
_SETUP_NAVIGATION = re.compile(
    r"\b(?:где|в каком\s+(?:разделе|меню|блоке))\b[^.!?;]{0,100}"
    r"\b(?:настро\w*|регулиров\w*|поднят\w*|повыс\w*|увелич\w*|измен\w*)\b[^.!?;]{0,32}"
    r"\b(?:лимит\w*|ограничени\w*|допустим\w+\s+сумм\w*)\b",
)
_GENERAL_LIMIT = re.compile(r"\bкако(?:й|е|ва)\b.{0,30}\b(?:лимит|ограничени)|\bкакие\b.{0,30}\b(?:лимит|ограничени)|"
                            r"\bсколько\b.{0,30}\b(?:можно\b.{0,20})?(?:перевест|переводит|отправит)")
_HARD_CAP = re.compile(r"максимальн\w*|предельн\w*|потолок|жестк\w*")
_MONTH = re.compile(r"месяц|месячн")
_CARD_TIME = re.compile(r"\bсколько\b.{0,65}(?:изготавлива|изготовлен|перевыпуска|перевыпуск|достав)|"
                        r"\bсколько\b.{0,15}\b(?:рабочих\s+)?дней\b.{0,38}(?:дела|изготов|перевыпуск|достав)|"
                        r"\bв какие сроки\b.{0,40}перевыпус\w*|"
                        r"\b(?:обычн\w+|стандартн\w+)\s+срок\w*.{0,35}(?:изготовлен|перевыпуск|достав)")
_CARD_REISSUE = re.compile(r"\bперевыпус\w*|взамен\s+(?:моей\s+)?стар\w+|замен\w+\s+стар\w+")
_CARD_CASE = re.compile(r"\b(?:узнай\w*|проверь\w*|проверить|уточнит\w*|где сейчас|на каком этапе|когда (?:я )?смогу забрать|"
                        r"курьер (?:не|опоздал)|почему не доставил|по моему адресу)\b")
_COURIER = re.compile(r"(?:достав\w*|курьер|привез\w*).{0,38}(?:домой|дома|на дом|на адрес)|"
                      r"(?:домой|дома|на дом|на адрес).{0,38}(?:достав|курьер|привез)")

_GUIDE_CONTEXT = {
    "sbp_limits": re.compile(r"(?:хочу|планирую)\s+(?:заранее\s+)?(?:планировать|спланировать|подготовить)\s+"
                             r"(?:(?:будущие|крупные|предстоящие|следующие)\s+)?(?:платежи|переводы)[!. ]*"),
    "card_reissue_time": re.compile(
        r"(?:заказывал[аи]?|заказал[аи]?|оформил[аи]? заказ)\s+(?:карту\s+)?"
        r"(?:на прошлой неделе|несколько дней назад|неделю назад|недавно)"
        r"(?:,\s+но\s+статус\s+(?:в приложении\s+)?не обновляется"
        r"(?:,\s+и\s+я переживаю,\s+что заявка потерялась)?)?[.! ]*",
    ),
}


def guide_for(question: str, topic: str) -> str | None:
    text = normalize_topic_text(question)
    if topic == "account_statement" and re.fullmatch(
        r"(?:(?:здравствуйте|добрый день|подскажите|пожалуйста)[,.! ]+)*"
        r"как (?:посмотреть|открыть|найти) (?:полную )?истори\w+ операций"
        r"(?: по (?:карте|счету)(?: [*•]+ ?\d{4})?)?(?: за (?:прошлый |этот |последний )?(?:год|месяц|квартал))?"
        r" и можно ли (?:выгрузить|скачать|сохранить) (?:ее )?в pdf[?.! ]*", text,
    ):
        return "history_export"
    if topic == "loan_rates" and information_intent(text) == "loan_catalog":
        return "loan_catalog"
    if topic == "digital_channels" and information_intent(text) == "balance_navigation":
        return "balance_navigation"
    if topic == "transfer_security_limits" and _TRANSFER.search(text):
        if _PERSONAL_LIMIT.search(text) or _TRANSFER_CASE.search(text):
            return None
        if _SETUP.search(text) or _SETUP_NAVIGATION.search(text):
            return "transfer_limit_setup"
        if _SBP.search(text) and _GENERAL_LIMIT.search(text) and not (_HARD_CAP.search(text) and _MONTH.search(text)):
            return "sbp_limits"
    if topic == "card_reissue" and _CARD_TIME.search(text) and _CARD_REISSUE.search(text) and not _CARD_CASE.search(text):
        return "card_reissue_time"
    if topic == "card_delivery" and re.search(r"\bкарт\w*|\bпластик", text) and not _CARD_CASE.search(text):
        if _COURIER.search(text) and re.search(r"\bможно\b|доступн\w*|вариант\w*", text):
            return "card_courier"
    if topic == "deposit_insurance" and re.search(r"вклад|депозит", text) and re.search(r"страхова|застрахован", text):
        if not re.search(r"сколько|какую сумму|лимит|мо(?:й|его)\s+вклад", text):
            return "deposit_insurance"
    return None


def has_only_guide_context(question: str, guide: str | None) -> bool:
    pattern = _GUIDE_CONTEXT.get(guide)
    if pattern is None or question.count("?") != 1:
        return False
    return bool(pattern.fullmatch(normalize_topic_text(question.partition("?")[2])))
