"""Optional read-only answers for the synthetic CRM replay. No provider calls."""
from datetime import date
import re

from .contract import AgentResponse, Reply


_STATES = {"manufacturing": "изготавливается", "shipping": "в доставке", "ready_for_pickup": "готова к выдаче"}


def _number(facts, key):
    value = facts[key]
    if type(value) is not int or value < 0:
        raise ValueError(key)
    return value


def _render(topic, text, product, as_of):
    facts = product["facts"]
    kind = product["kind"]
    if topic == "card_delivery" and kind == "card_order" and re.search(r"готов|достав|изготов|забрать", text):
        state = _STATES[facts["status"]]
        branch = _number(facts, "pickup_branch_number")
        ready = date.fromisoformat(facts["estimated_ready_on"])
        updated = date.fromisoformat(facts["status_updated_on"])
        low, high = (_number(facts, f"standard_issue_{side}_days") for side in ("min", "max"))
        if not branch or updated > as_of or low > high or ready < as_of:
            return None
        eta = "" if facts["status"] == "ready_for_pickup" else f" Ожидаемая дата готовности — {ready:%d.%m.%Y}."
        return (f"Карта {state}.{eta} Получение в тестовом отделении №{branch}. "
                f"Обычный срок изготовления и доставки — {low}–{high} дн. Статус обновлён {updated:%d.%m.%Y}.")
    if topic == "loan_payment_schedule" and kind == "loan" and re.search(r"ближайш|следующ", text):
        day = date.fromisoformat(facts["next_payment_on"])
        if day < as_of:
            return None
        payment = _number(facts, "next_payment_rub")
        result = f"Следующий платёж — {day:%d.%m.%Y}, сумма — {payment} ₽."
        if "остаток" in text:
            result += f" Остаток задолженности — {_number(facts, 'outstanding_rub')} ₽."
        if "выплатил" in text:
            result += f" Уже выплачено {_number(facts, 'total_paid_rub')} ₽."
        return result
    if topic == "account_statement" and kind == "statement_account":
        months = _number(facts, "archive_months")
        if "печат" in text and "три месяца" in text and months >= 3 and facts["paper_with_stamp_available"] is True:
            days = _number(facts, "paper_processing_days")
            return (f"Бумажную выписку с печатью за три месяца можно запросить в отделении банка. "
                    f"Подготовка займёт {days} дн. Уточните требования к документу в визовом центре.")
        if ("pdf" in text and "прошлый год" in text and months >= 12 + as_of.month
                and facts["pdf_available"] is True and "PDF" in facts["document_formats"]
                and facts["history_menu"] == ["Счета", "Выписки и справки"]):
            return (f"В тестовом банковском приложении откройте «Счета» → «Выписки и справки», выберите "
                    f"счёт карты и весь {as_of.year - 1} год. Доступна выгрузка в PDF. На демосайте выгрузки нет.")
    return None


def demo_answer(answer: AgentResponse, text: str, segment: str, record: dict, day: str):
    """Resolve only a single first-line request with a matching dated demo record."""
    route = answer.routing
    if (not route or route.first_queue != "L1" or route.requires_hitl_review or answer.safety_flags
            or answer.reply or answer.needs_clarification or segment == "private" or answer.entities.get("operation_intent") == "execute"):
        return answer, None
    try:
        client, product = record["client"], record["product"]
        if (client["segment"] != segment or product["client_id"] != client["client_id"]
                or product["as_of"] != day or not re.fullmatch(r"SYN-[a-z_]+-\d+", product["product_id"])):
            return answer, None
        for field in ("account_tails", "card_tails"):
            if field in answer.entities and answer.entities[field] != [product["facts"].get("masked_tail")]:
                return answer, None
        as_of = date.fromisoformat(day)
        content = _render(answer.subcategory, text.casefold(), product, as_of)
    except (ValueError, KeyError, TypeError):
        return answer, None
    if not content:
        return answer, None
    source = "synthetic_bank.products#" + product["product_id"]
    reply = Reply(text=f"Тестовые данные на {as_of:%d.%m.%Y}. {content}", sources=[source], grounding=1)
    return answer.model_copy(update={"reply": reply, "confidence": 1.0}), source
