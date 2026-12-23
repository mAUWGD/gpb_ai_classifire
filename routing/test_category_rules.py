"""Regression cases written separately from the dataset rows."""

import unittest

from .category_rules import rule_category, template_key
from .classifier import MessageClassifier


class CategoryRulesTests(unittest.TestCase):
    def test_domain_examples(self):
        cases = (
            ("complaint", "Оператор грубил. Прошу зарегистрировать обращение на качество поддержки."),
            ("complaint", "Мне уже неделю присылают формальные отписки по обращению."),
            ("complaint", "Неприемлемое обслуживание в отделении: менеджер не принял документы."),
            ("dbo_tech", "Мобильное приложение зависает после авторизации и показывает белый экран."),
            ("dbo_tech", "Код подтверждения не приходит, поэтому не могу войти в онлайн-банк."),
            ("dbo_tech", "Не могу авторизоваться в личном кабинете, чтобы оплатить кредит."),
            ("cards", "Курьер перенёс доставку дебетовой карточки. Как узнать новую дату?"),
            ("cards", "Оплата пластиком на кассе не проходит, терминал показывает отказ."),
            ("credits", "Что нужно для оформления кредитных каникул по ипотеке?"),
            ("credits", "Когда спишется очередной взнос по автокредиту?"),
            ("deposits", "Срок депозита заканчивается. Есть ли автоматическая пролонгация?"),
            ("deposits", "Хочу узнать условия накопительного счета."),
            ("account_info", "Можно ли скачать выписку по переводам за квартал?"),
            ("account_info", "Где заказать документ с остатком на счете для посольства?"),
            ("payments_transfers", "В приложении платёж по СБП прошёл, но получатель его не видит."),
            ("payments_transfers", "Нужно отправить средства по номеру телефона. Какой дневной предел?"),
            ("fraud_security", "Мне пришло уведомление о покупке, которую я не совершала."),
            ("fraud_security", "Я продиктовал код незнакомцу, который представился сотрудником банка."),
            ("tariffs_fees", "Сколько стоят уведомления об операциях и как их отключить?"),
            ("tariffs_fees", "В каком тарифе нулевая комиссия за пакет услуг?"),
            ("other", "Здравствуйте. Ничего не получается."),
            (None, "Здравствуйте, у меня вопрос к банку."),
        )
        for expected, message in cases:
            with self.subTest(message=message):
                self.assertEqual(rule_category(message), expected)

    def test_template_groups_amount_dates_and_masked_numbers(self):
        first = "Перевод 5 000 ₽ от 1.02.2026 на счёт 12345*****9876"
        second = "Перевод 900 ₽ от 3.08.2025 на счёт 67890*****1234"
        self.assertEqual(template_key(first), template_key(second))
        self.assertNotEqual(template_key(first), template_key("Платёж на 900 ₽"))

    def test_rule_does_not_inherit_probability_from_different_ml_category(self):
        class CardModel:
            classes_ = ["cards", "complaint"]

            def predict(self, features):
                return ["cards"]

            def predict_proba(self, features):
                return [[0.95, 0.05]]

        classifier = MessageClassifier.from_artifacts({
            "vectorizer.pkl": None,
            "category_model.pkl": CardModel(),
            "subcategory_models.pkl": {"complaint": object(), "cards": object()},
            "complexity_model.pkl": None,
            "priority_model.pkl": None,
        })
        self.assertEqual(
            classifier._category("Хочу подать жалобу на обслуживание", None),
            ("complaint", None, "rule"),
        )


if __name__ == "__main__":
    unittest.main()
