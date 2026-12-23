"""Separate contrast examples for the trained intent model."""

import unittest
from collections import Counter

from .main import process_message
from .operation_classifier import predict_operation


EXAMPLES = {
    "procedure": (
        "Как я могу вернуть свои деньги?",
        "Что требуется от меня для возврата неиспользованной платы?",
        "Вернуть плату за год реально, и куда обратиться сначала?",
        "Какую форму нужно заполнить для отмены платежа?",
        "Подскажите, есть ли возможность закрыть вклад через личный кабинет?",
        "Can I get my fee back without visiting a branch?",
        "Мне интересно, получится ли досрочно погасить остаток долга в выходной.",
        "Исчерпан предел, каким способом повысить потолок перевода?",
    ),
    "execute": (
        "Верните мои деньги",
        "Не могли бы вы перечислить мне сумму обратно?",
        "Сообщите статус, а если перевод отклонён, верните средства отправителю.",
        "Сначала расскажите, какие есть варианты, но также заблокируйте карту немедленно.",
        "Would you put the charge back into my account?",
        "Зачислите обратно списанную плату.",
        "Требую, чтобы вы отменили платёж сегодня.",
        "Разблокируйте, если проверка пройдена.",
    ),
    "other": (
        "Картой пока пользоваться не получается, с чем это связано?",
        "Расскажите, что стало с платежом, деньги до сих пор не поступили.",
        "Можно узнать, под каким номером зарегистрирован мой запрос?",
        "Сколько осталось до готовности выписки?",
    ),
}


class OperationClassifierTests(unittest.TestCase):
    def test_contrast_examples(self):
        matrix = Counter((expected, predict_operation(text).label)
                         for expected, examples in EXAMPLES.items() for text in examples)
        self.assertEqual(matrix["execute", "execute"], len(EXAMPLES["execute"]))
        self.assertEqual(matrix["procedure", "execute"], 0)
        self.assertGreaterEqual(matrix["procedure", "procedure"], 7)
        self.assertEqual(matrix["other", "other"], len(EXAMPLES["other"]))

    def test_the_same_action_has_different_routes_depending_on_the_actor(self):
        cases = (
            ("Как я могу вернуть свои деньги?", "l2", "operation_procedure_question"),
            ("Верните мои деньги", "escalated", "financial_or_irreversible_action"),
            ("Как я могу вернуть деньги? Я не совершал эту операцию.", "escalated", "suspected_fraud"),
        )
        for text, route, reason in cases:
            with self.subTest(text=text):
                result = process_message(text)
                self.assertEqual((result["resolution_type"], result["reason"]), (route, reason))
