"""Identify catalog questions and requests to view an account balance."""

import re
from typing import Literal

InformationIntent = Literal["loan_catalog", "balance_navigation", "balance_amount"]

_POLITE_INTRO = re.compile(
    r"^(?:(?:здравствуйте|добрый (?:день|вечер)|привет)[!,.: ]+)?"
    r"(?:(?:подскажите|расскажите|скажите|перечислите|можете (?:рассказать|подсказать))"
    r"(?:\s*,?\s+пожалуйста)?[, :]+)?"
)
_POLITE_END = re.compile(r"(?:[!?., ]+)(?:пожалуйста|спасибо)[.!? ]*$")

_LOANS = r"(?:(?:виды|типы|варианты) (?:кредита|кредитов|кредитования|займов)|кредиты|кредитные (?:продукты|программы)|займы)"
_BANK = r"(?:у вас|в (?:вашем )?банке|(?:ваш )?банк(?:а)?|вы)"
_OFFER = r"(?:есть|бывают|доступн[ыо]|предлага(?:ете|ет|ются)|предоставля(?:ете|ет|ются)|выда(?:ете|ет|ются)|можно (?:взять|оформить|получить))"
_LOAN_CATALOG = re.compile(
    rf"(?:(?:(?:какие|каковы) (?:{_BANK} )?(?:{_OFFER} )?)?{_LOANS}"
    rf"(?: {_BANK})?(?: {_OFFER})?(?: {_BANK})?"
    rf"|(?:список|перечень|линейка) (?:кредитов|кредитных продуктов|кредитных программ|займов)(?: {_BANK})?"
    rf"|что (?:у вас )?есть из (?:кредитов|займов)"
    rf"|что из (?:кредитов|займов) (?:{_BANK} )?{_OFFER})"
    r"(?: для (?:физлиц|физических лиц|частных клиентов))?"
)

_ACCOUNT = r"(?:(?:моей|моем|своей|своем|дебетовой|текущем) )?(?:карте|счете)"
_BALANCE = r"(?:(?:мой|свой|доступный|текущий) )?(?:баланс|остаток)"
_BALANCE_OF = rf"(?: (?:карты|счета)| (?:на|по) {_ACCOUNT})?"
_IN_APP = r"(?:в (?:мобильном )?приложении|в интернет[- ]банке|на (?:нашем |вашем |демонстрационном )?(?:демо)?сайте)"
_BALANCE_NAVIGATION = re.compile(
    rf"(?:где|как|в каком разделе(?: приложения)?)(?: мне)?(?: {_IN_APP})? (?:посмотреть|узнать|проверить|увидеть|найти)"
    rf" {_BALANCE}{_BALANCE_OF}(?: {_IN_APP})?"
)
_BALANCE_AMOUNT = re.compile(
    rf"(?:сколько(?: у меня)?(?: денег| средств| денег осталось)?(?: у меня)? на (?:балансе|{_ACCOUNT})"
    rf"|сколько (?:осталось|доступно)(?: денег| средств)? на (?:балансе|{_ACCOUNT})"
    rf"|(?:какой(?: у меня)?|покажите|проверьте|посмотрите) {_BALANCE}(?: у меня)?{_BALANCE_OF}"
    rf"|{_BALANCE}{_BALANCE_OF})"
)


def information_intent(normalized_text: str) -> InformationIntent | None:
    """Match a self-contained question, without accepting an unrelated instruction."""
    question = _POLITE_END.sub("", _POLITE_INTRO.sub("", normalized_text)).strip(" ?!.")
    if _LOAN_CATALOG.fullmatch(question):
        return "loan_catalog"
    if _BALANCE_NAVIGATION.fullmatch(question):
        return "balance_navigation"
    if _BALANCE_AMOUNT.fullmatch(question):
        return "balance_amount"
    return None
