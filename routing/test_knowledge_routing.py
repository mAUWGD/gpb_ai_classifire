"""Manual queue labels for new KB topics, separate from the project dataset."""

import unittest

from .main import process_message
from .test_routing_policy import FixedClassifier


# (KB subcategory, first queue, required HITL review, example)
NEW_TOPIC_CASES = (
    ("virtual_card", "L1", False, "Чем виртуальная карта отличается от пластиковой?"),
    ("credit_card_grace_period", "L1", False, "На что распространяется грейс по кредитной карте?"),
    ("credit_card_minimum_payment", "L1", False, "Когда вносится минимальный платёж по кредитке?"),
    ("deposit_insurance", "L1", False, "Застрахован ли депозит физического лица?"),
    ("interest_income_tax", "L1", False, "Удерживается ли НДФЛ с дохода по вкладам?"),
    ("debt_burden", "L1", False, "Что означает показатель долговой нагрузки при заявке?"),
    ("qr_payment", "L1", False, "Как отсканировать QR-код для оплаты в магазине?"),
    ("autopay", "L1", False, "Где найти инструкцию по настройке автоплатежа?"),
    ("biometric_login", "L1", False, "Поддерживается ли распознавание лица при входе?"),
    ("device_requirements", "L1", False, "Какая минимальная версия iOS требуется приложению?"),
    ("transfer_safety", "L1", False, "Где можно проверить имя получателя перед переводом?"),
    ("deposit_closure", "L2", False, "Как закрыть вклад? Хочу уточнить порядок получения остатка."),
    ("refinancing_terms", "L2", False, "Возможно рефинансирование автокредита из другого банка?"),
    ("savings_account_terms", "L1", False, "Какой остаток учитывается по накопительному счёту?"),
    ("cross_border_transfers", "L2", False, "Какие документы нужны, если отправлять валютный перевод?"),
    ("card_subscriptions", "L2", False, "Где можно увидеть мои активные подписки по карте?"),
    ("chargeback", "L2", False, "Какие документы прикладываются при подаче на чарджбэк?"),
    ("incorrect_or_duplicate_debit", "L2", False, "За один заказ с карты списали два раза, что делать?"),
    ("autopay", "HITL", True, "Настройте автоплатёж за телефон с моего счёта."),
    ("device_phone_change", "HITL", True, "Измените привязанный номер телефона для входа."),
    ("loan_payment_reschedule", "HITL", True, "Перенесите дату платежа по кредиту на 20-е число."),
    ("chargeback", "HITL", True, "Инициируйте чарджбэк по этой покупке."),
    ("unauthorized_transactions", "HITL", True, "В выписке не моя покупка. Можете проверить?"),
    ("lost_card_or_phone", "HITL", True, "Моя карта потерялась, где посмотреть её статус?"),
    ("service_complaint", "L2", True, "Я недоволен обслуживанием в офисе, вопрос так и не решили."),
    ("transfer_return", "L2", True, "Перевод всё ещё в обработке. Проверьте статус, а если его отменили, верните средства."),
)


class KnowledgeRoutingTests(unittest.TestCase):
    def test_new_topic_examples_and_critical_review(self):
        for topic, queue, review, text in NEW_TOPIC_CASES:
            with self.subTest(topic=topic, expected_queue=queue, text=text):
                result = process_message(text)
                self.assertEqual(result["classification"]["subcategory"], topic)
                self.assertEqual(result["first_queue"], queue)
                self.assertEqual(result["requires_hitl_review"], review)
                self.assertIsNone(result["response"])

    def test_legacy_labels_and_confidence_cannot_change_routing(self):
        for _, _, _, text in (NEW_TOPIC_CASES[0], NEW_TOPIC_CASES[14], NEW_TOPIC_CASES[-2]):
            with self.subTest(text=text):
                original = process_message(text)
                contradictory = process_message(text, classifier=FixedClassifier(
                    "fraud_security", "fraud_report", priority="critical", complexity="escalation", confidence=1.0
                ))
                for key in ("first_queue", "requires_hitl_review", "reason", "work_items"):
                    self.assertEqual(original[key], contradictory[key])


if __name__ == "__main__":
    unittest.main()
