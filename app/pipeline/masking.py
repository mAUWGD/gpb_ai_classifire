"""Маскирование ПДн перед записью в тикеты, трейсы и логи. Сырой текст остаётся только в messages."""

import re

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_CARD = re.compile(r"\b(\d{4})[ -]?(\d{4})[ -]?(\d{4})[ -]?(\d{4})\b")
_PHONE = re.compile(r"(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}")
_LONG_NUMBER = re.compile(r"\b\d{16,20}\b")


def mask_obj(value):
    """Рекурсивно маскирует строки в словарях и списках (параметры действий, комментарии)."""
    if isinstance(value, str):
        return mask_pii(value)
    if isinstance(value, dict):
        return {k: mask_obj(v) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_obj(v) for v in value]
    return value


def mask_pii(text: str) -> str:
    text = _EMAIL.sub("[email]", text)
    text = _CARD.sub(lambda m: f"**** {m.group(4)}", text)
    text = _PHONE.sub("[phone]", text)
    text = _LONG_NUMBER.sub("[account]", text)
    return text
