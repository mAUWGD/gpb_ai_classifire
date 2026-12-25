"""Check a client wording for every knowledge base topic and verify the API."""

import unittest
from unittest.mock import Mock, patch

from .knowledge_taxonomy import TOPICS_BY_ID, classify_knowledge, source_sections
from .main import process_message


EXAMPLES = {
    "card_products": "Как выпустить зарплатную карту?",
    "card_delivery": "Курьер задержался. Где посмотреть доставку карты?",
    "debit_card_fees": "Какую комиссию берут за обслуживание дебетовой карты?",
    "card_cash_withdrawal": "Сколько стоит снятие наличных в чужом банкомате?",
    "debit_card_limits": "Какой лимит на покупки по дебетовой карте?",
    "cashback_accrual": "Почему не начислили бонусные баллы за покупки?",
    "cashback_categories": "Можно ли менять категории повышенного кэшбэка каждый месяц?",
    "credit_card_conditions": "Какие условия у кредитки на 120 дней?",
    "credit_card_grace_period": "Работает ли льготный период при снятии наличных с кредитки?",
    "credit_card_minimum_payment": "Где проверить минимальный платёж по кредитной карте?",
    "card_blocking": "Почему оплата не прошла, карта заблокирована?",
    "card_unblocking": "Как разблокировать карту, если она моя?",
    "card_reissue": "Нужен перевыпуск из-за окончания срока действия карты.",
    "card_closure": "Хочу закрыть старую карту с нулевым балансом.",
    "virtual_card": "Можно ли заказать виртуальную карту для покупок в интернете?",
    "supplementary_card": "Как получить дополнительную карту для семьи?",
    "card_abroad": "Смогу ли пользоваться картой за границей?",
    "card_fx_conversion": "По какому курсу списания конвертация при оплате картой?",
    "deposit_opening": "Где можно открыть новый вклад?",
    "deposit_insurance": "Мои средства на вкладе застрахованы?",
    "deposit_rates": "Какая ставка по депозиту на девять месяцев?",
    "deposit_interest_payout": "Есть ли у вклада капитализация?",
    "deposit_income_calculator": "Где есть калькулятор дохода по вкладу?",
    "deposit_topup_withdrawal": "Можно пополнить открытый вклад в середине срока?",
    "deposit_early_termination": "Сколько потеряю при досрочном расторжении вклада?",
    "deposit_renewal": "Есть ли автоматическая пролонгация депозита?",
    "deposit_closure": "Как закрыть вклад и получить остаток?",
    "savings_account_terms": "Как начисляют проценты на накопительный счёт?",
    "interest_income_tax": "Берётся ли НДФЛ с процентного дохода по депозиту?",
    "cash_loan": "Какие условия у кредита наличными?",
    "auto_loan": "Можно взять автокредит на машину с пробегом?",
    "mortgage": "Что нужно знать о ставке по ипотеке?",
    "loan_total_cost": "Что включает ПСК на первой странице договора?",
    "loan_rates": "От чего зависит ставка по кредиту?",
    "borrower_requirements": "Какой трудовой стаж нужен заёмщику?",
    "loan_documents": "Какие документы принести при оформлении ипотеки?",
    "debt_burden": "Как в банке рассчитывают ПДН?",
    "borrower_rights": "Где перечислены права заёмщика?",
    "loan_payment_schedule": "Где найти график платежей по моему кредиту?",
    "loan_early_repayment": "Как частично погасить кредит досрочно?",
    "loan_balance_certificate": "Как получить справку о закрытии кредита?",
    "loan_restructuring": "Как подать заявку на реструктуризацию кредита?",
    "credit_holidays": "Мне нужны кредитные каникулы. Куда написать?",
    "loan_payment_reschedule": "Можно перенести дату платежа на день зарплаты?",
    "loan_arrears": "Что будет при просрочке ежемесячного взноса?",
    "loan_insurance_terms": "Как отказаться от страховки по кредиту в период охлаждения?",
    "refinancing_terms": "Можно объединить кредиты других банков при рефинансировании?",
    "internal_transfers": "Как перевести деньги между своими счетами?",
    "recipient_details": "Как сделать перевод по БИК и номеру счёта?",
    "bills_and_services": "Можно оплатить ЖКХ в мобильном приложении?",
    "qr_payment": "Где сканировать QR-код продавца при оплате?",
    "sbp_terms": "Как отправить деньги по СБП?",
    "transfer_security_limits": "Какой лимит на переводы по СБП в месяц?",
    "transfer_fees": "Как узнать комиссию за перевод в другой банк?",
    "transfer_status": "Что означает статус перевода в обработке?",
    "transfer_trace": "Перевод списали, но он не дошёл получателю. Как его найти?",
    "transfer_return": "Как вернуть перевод, если указал неверные реквизиты?",
    "autopay": "Как настроить автоплатёж за мобильную связь?",
    "payment_templates": "Как сохранить реквизиты перевода в шаблон?",
    "cross_border_transfers": "Можно отправить валютный перевод за границу?",
    "digital_channels": "Есть ли у банка интернет-банк для компьютера?",
    "first_registration": "Как зарегистрироваться в мобильном приложении?",
    "password_recovery": "Забыл пароль от приложения. Как его восстановить?",
    "device_phone_change": "Сменил телефон. Как повторно привязать номер?",
    "biometric_login": "Можно ли настроить вход по отпечатку пальца?",
    "app_launch_failure": "После обновления банковское приложение сразу вылетает.",
    "sms_login_code": "Не приходит код из SMS, поэтому не могу войти.",
    "login_error_outage": "Не могу войти: написано, что идут технические работы.",
    "missing_card_in_app": "В приложении перестала отображаться карта.",
    "app_payment_failure": "В приложении не проходит платёж за покупку.",
    "account_statement": "Где скачать выписку по счету за квартал?",
    "bank_certificate": "Можно получить справку о балансе для визы?",
    "mobile_alerts": "Как отключить платное SMS-информирование?",
    "card_subscriptions": "Где посмотреть список подписок, по которым снимают деньги?",
    "app_installation": "Где скачать приложение банка?",
    "device_requirements": "Какие версии Android поддерживает приложение?",
    "support_channels": "Как связаться с банком по горячей линии?",
    "case_registration_tracking": "Где увидеть статус моего обращения?",
    "service_complaint": "Куда подать жалобу на качество обслуживания?",
    "legal_regulatory_complaint": "Если мы не решим спор, я обращусь в суд.",
    "chargeback": "Как подать заявление на чарджбэк?",
    "incorrect_or_duplicate_debit": "Банк списал два раза за одну покупку.",
    "refund_guidance": "Как я могу вернуть свои деньги?",
    "unauthorized_transactions": "Кто-то оплатил покупку, я не совершал эту операцию.",
    "social_engineering": "Мне звонили из службы безопасности банка и просили код.",
    "lost_card_or_phone": "Потерял телефон с банковским приложением.",
    "card_verification": "Как работает 3-D Secure при покупках в интернете?",
    "credentials_safety": "Можно ли сообщать сотруднику ПИН-код?",
    "transfer_safety": "Как проверить имя получателя перед переводом?",
}


class KnowledgeTaxonomyTests(unittest.TestCase):
    def test_semantic_topic_wins_and_safety_rules_do_not_change_labels(self):
        with patch(f"{classify_knowledge.__module__}.match_topic", return_value=("loan_rates", 0.8, 0.2)):
            match = classify_knowledge("Как заблокировать карту?")
            self.assertEqual(match["subcategory"], "loan_rates")
            self.assertEqual(match["match_method"], "semantic_similarity")
            result = process_message("С карты списали деньги, операцию не совершал.")
            self.assertEqual(result["classification"]["subcategory"], "loan_rates")
            self.assertEqual(result["first_queue"], "HITL")
            self.assertTrue(result["requires_hitl_review"])

    def test_each_topic_has_a_source_and_a_recognized_client_wording(self):
        self.assertEqual(set(EXAMPLES), TOPICS_BY_ID.keys())
        sections = source_sections()
        for expected, text in EXAMPLES.items():
            with self.subTest(topic=expected, text=text):
                match = classify_knowledge(text)
                self.assertIsNotNone(match)
                self.assertEqual(match["subcategory"], expected)
                self.assertEqual(match["sources"], [sections[s] for s in TOPICS_BY_ID[expected].sections if s in sections])

    def test_known_topics_from_outside_the_training_labels_reach_the_handler(self):
        classifier = Mock()
        classifier.predict.return_value = {"category": "legacy_example"}
        for subcategory in ("credit_card_grace_period", "debt_burden", "autopay", "device_requirements"):
            with self.subTest(topic=subcategory):
                text = EXAMPLES[subcategory]
                topic = TOPICS_BY_ID[subcategory]
                result = process_message(text, classifier=classifier)
                self.assertEqual(result["classification"]["category"], topic.category)
                self.assertEqual(result["classification"]["subcategory"], subcategory)
                self.assertEqual(result["classification"]["category_source"], "knowledge_base")
                self.assertEqual(result["classification"]["routing_category"], "legacy_example")
                self.assertIsNone(result["response"])

    def test_outside_taxonomy_is_not_assigned_a_topic(self):
        self.assertIsNone(classify_knowledge("Как приготовить тыквенный суп?"))


if __name__ == "__main__":
    unittest.main()
