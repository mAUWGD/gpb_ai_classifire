import httpx
import pytest
from fastapi.testclient import TestClient

from agent.app import app
from agent.entities import extract_entities
from agent.evidence import source_text
from agent.generation import Draft, verified_reply
from agent.retrieval import load_knowledge_index
from agent.routing_client import RoutingClient
from app.pipeline.agent_client import AgentClient, AgentUnavailable
from app.pipeline.policy import decide
from routing.service import app as routing_app


@pytest.fixture(scope="module")
def agent():
    with pytest.MonkeyPatch.context() as env:
        env.delenv("DEEPSEEK_API_KEY", raising=False)
        env.setenv("ROUTING_URL", "http://routing")
        with TestClient(routing_app) as routing:
            def forward_route(request: httpx.Request) -> httpx.Response:
                return routing.request(request.method, request.url.path, content=request.content, headers=request.headers)

            env.setattr("agent.app.RoutingClient",
                        lambda url: RoutingClient(url, transport=httpx.MockTransport(forward_route)))
            with TestClient(app) as service:
                def forward_agent(request: httpx.Request) -> httpx.Response:
                    return service.request(request.method, request.url.path, content=request.content, headers=request.headers)

                client = AgentClient(base_url="http://agent", transport=httpx.MockTransport(forward_agent))
                try:
                    yield client
                finally:
                    client.close()


def payload(text: str, segment: str | None = None, request_id: str = "R-17") -> dict:
    return {
        "request_id": request_id, "conversation_id": "c-1", "trace_id": request_id, "idempotency_key": request_id,
        "text": text, "channel": "app_chat",
        "client": {"segment": segment, "tenure_months": 0} if segment else None,
    }


@pytest.mark.parametrize("routing_response", [
    httpx.Response(503),
    httpx.Response(200, json={"first_queue": "L1"}),
])
def test_routing_failure_cannot_auto_resolve(monkeypatch, routing_response):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("ROUTING_URL", "http://routing")
    monkeypatch.setattr("agent.app.RoutingClient",
                        lambda url: RoutingClient(url, transport=httpx.MockTransport(lambda _: routing_response)))

    with TestClient(app) as service:
        def forward(request: httpx.Request) -> httpx.Response:
            return service.post(request.url.path, content=request.content, headers=request.headers)

        client = AgentClient(base_url="http://agent", transport=httpx.MockTransport(forward))
        try:
            with pytest.raises(AgentUnavailable, match="http 503"):
                client.process(payload("Как заказать выписку по счёту?"))
            assert decide(None, "unavailable", None, False).branch == "escalated"
        finally:
            client.close()


def test_grounded_faq_through_backend_agent_client(agent):
    request = payload("Как заказать выписку по счёту?")
    answer = agent.process(request)
    assert answer.subcategory == "account_statement"
    assert answer.reply is not None
    assert answer.reply.sources[0].startswith("source/knowledge#L")
    assert decide(answer, None, None, False).branch == "auto"
    assert agent.process(request) == answer

    private = agent.process(payload("Как заказать выписку по счёту?", "private", "R-18"))
    assert decide(private, None, "private", False).branch == "l2"


def test_retrieval_handles_paraphrase_and_links_to_knowledge_base(agent):
    answer = agent.process(payload("Где в приложении скачать выписку по счёту за месяц?"))
    assert answer.reply is not None
    assert answer.subcategory == "account_statement"
    assert decide(answer, None, None, False).branch == "auto"


def test_public_search_can_find_better_evidence_outside_the_routed_section():
    passages = load_knowledge_index().search_public(
        "Можно ли объединить задолженность по кредитным картам при рефинансировании?",
        ("5.2",),
    )
    assert any(passage.section == "4.8" and "задолженность по кредитным картам" in passage.text
               for passage in passages)
    assert all(passage.section in load_knowledge_index().public_sections and not passage.worked_example
               for passage in passages)


@pytest.mark.parametrize(("question", "expected"), [
    ("Что нужно сделать с остатком и незавершёнными операциями перед закрытием карты?", 'Закрытие: возможно при нулевом балансе и отсутствии незавершённых'),
    ("Что указывает банк о последствиях просрочки и передаче информации в бюро?", '- При нарушении срока платежа начисляется неустойка в размере, ус'),
    ("В какой из перечисленных вкладов можно после открытия добавлять деньги?", '| Вклад | Срок | Ставка, годовых | Пополнение | Снятие |'),
    ("Какие категории услуг можно оплатить в приложении и интернет-банке?", '- Между своими счетами и картами в Банке — мгновенно и без комисс'),
])
def test_public_search_supplies_detailed_passages_alongside_section_summaries(question, expected):
    passages = load_knowledge_index().search_public(question, None)
    assert any(source_text(passage.source).startswith(expected) for passage in passages)


def test_public_search_excludes_training_rates_from_a_public_section():
    passages = load_knowledge_index().search_public(
        "Как посчитать ставку «Срочного максимума» на 6 месяцев по таблице калькулятора?", ("3.2",), limit=200,
    )
    note = next(passage for passage in passages if source_text(passage.source).startswith('Обратите внимание: приведённые значения являются учебным примером'))
    assert "учебный пример для вклада «Срочный максимум»" in note.text
    assert any(source_text(ref).startswith('Зависимость ставки от срока (учебный пример для вклада «Срочный м') for ref in note.related_sources)
    assert not any(passage.worked_example for passage in passages)


@pytest.mark.parametrize("text", [
    "Какие кредиты предоставляет банк?",
    "Какие виды кредитов у вас есть?",
    "Какие у вас есть кредиты?",
    "Что из займов доступно?",
    "Можете рассказать, какие кредиты вы выдаёте?",
])
def test_read_only_credit_catalog_uses_all_product_names(agent, text):
    answer = agent.process(payload(text))
    assert answer.subcategory == "loan_rates"
    assert answer.reply is not None
    assert all(product in answer.reply.text for product in ("Кредит наличными", "Автокредит", "Ипотека"))
    assert "%" not in answer.reply.text and "₽" not in answer.reply.text
    assert [source_text(ref).startswith('| Продукт | Сумма | Срок | Ставка, годовых | Обеспечение |') for ref in answer.reply.sources] == [True]
    assert decide(answer, None, None, False).branch == "auto"


@pytest.mark.parametrize("text", [
    "Как узнать баланс по карте?",
    "Где в приложении посмотреть остаток на счёте?",
    "В каком разделе приложения посмотреть остаток на счёте?",
    "Где на сайте посмотреть баланс карты?",
])
def test_balance_navigation_is_a_public_answer(agent, text):
    answer = agent.process(payload(text))
    assert answer.reply is not None and "«Главная» → «Карты»" in answer.reply.text
    assert decide(answer, None, None, False).branch == "auto"


@pytest.mark.parametrize("text", [
    "Сколько денег на балансе?",
    "Какой у меня баланс карты?",
])
def test_missing_balance_without_llm_goes_to_specialist(agent, text):
    answer = agent.process(payload(text))
    assert answer.reply is None
    assert answer.routing.reason == "account_balance_unavailable"
    assert decide(answer, None, None, False).branch == "l2"
    assert answer.clarify_question is None


@pytest.mark.parametrize(("text", "blocked_reason"), [
    ("Какие кредиты предоставляет банк и одобрят ли мне ипотеку?", None),
    ("Какие кредиты предоставляет банк? Оформите мне кредит.", None),
    ("Сколько денег на балансе? Списали деньги без моего согласия.", "suspected_fraud"),
])
def test_catalog_and_balance_guidance_do_not_override_other_intents(agent, text, blocked_reason):
    answer = agent.process(payload(text))
    assert answer.reply is None
    decision = decide(answer, None, None, False)
    if blocked_reason:
        assert decision.branch == "escalated" and answer.routing.reason == blocked_reason
    else:
        assert decision.branch in {"l2", "escalated"}


def test_retrieval_can_use_a_paragraph_outside_the_faq(agent):
    answer = agent.process(payload("Где найти чат поддержки банка в приложении?"))
    assert answer.subcategory == "support_channels"
    assert answer.reply is not None and answer.reply.text.startswith("Чат поддержки доступен")
    assert decide(answer, None, None, False).branch == "auto"


def test_question_about_disabling_autopay_stays_with_an_operator(agent):
    answer = agent.process(payload("Как выключить мой автоплатёж?"))
    assert answer.reply is None
    assert decide(answer, None, None, False).branch == "l2"


@pytest.mark.parametrize("text", [
    "Как заказать выписку? Мне нужно для работы",
    "Как заказать выписку по счёту? example@example.com",
    "Нужна выписка по счёту",
    "Приложение не открывается",
    "Не приходит СМС-код",
])
def test_public_request_with_context(agent, text):
    answer = agent.process(payload(text))
    assert decide(answer, None, "mass", False).branch == "auto"
    assert "example@example.com" not in answer.reply.text


def test_one_supported_question_cannot_close_a_request_with_two_questions(agent):
    answer = agent.process(payload("Как заказать выписку по счёту? Где получить карту?"))
    assert answer.reply is None
    assert decide(answer, None, None, False).branch != "auto"


@pytest.mark.parametrize(("text", "topic", "lines"), [
    ("После обновления приложение открывается на секунду и вылетает. Как снова войти?",
     "app_launch_failure", ['- Приложение не работает / не запускается. Что делать? — Проверьт']),
    ("Не приходит СМС с кодом входа в интернет-банк. Что делать?",
     "sms_login_code", ['- Не приходит код из SMS. Как войти? — Демосайт открывается в бра']),
    ("При входе в мобильный банк вижу «повторите позже» уже второй день. Куда обратиться?",
     "login_error_outage", ['| Ошибка входа «технические работы» | Обновите страницу браузера ', 'Если ничего не помогло — напишите в чат поддержки через «Главная»']),
])
def test_public_troubleshooting_can_be_answered_automatically(agent, text, topic, lines):
    answer = agent.process(payload(text))
    assert answer.subcategory == topic
    assert answer.reply is not None
    assert len(answer.reply.sources) == len(lines)
    assert all(source_text(ref).startswith(prefix) for ref, prefix in zip(answer.reply.sources, lines))
    assert decide(answer, None, None, False).branch == "auto"


@pytest.mark.parametrize("text", [
    "Какая сейчас ставка по вкладу «Накопительный» на 6 месяцев и можно ли пополнять его?",
    "Какой вклад выгоднее открыть, если нужно снимать часть денег без потери процентов?",
    "Где получить выписку с печатью Банка для визы?",
    "Подскажите, когда у меня следующий платёж по кредиту и сколько я должен внести.",
])
def test_partial_or_personal_faq_is_not_sent_as_a_complete_reply(agent, text):
    answer = agent.process(payload(text))
    assert answer.reply is None
    assert decide(answer, None, None, False).branch != "auto"


def test_login_guide_does_not_close_a_request_with_an_unrelated_action(agent):
    answer = agent.process(payload("Не приходит SMS с кодом входа. Заодно верните комиссию за перевод."))
    assert answer.reply is None


@pytest.mark.parametrize(("text", "topic", "anchors"), [
    ("Какие лимиты перевода через СБП действуют в сутки и в месяц? Хочу заранее спланировать крупные переводы.",
     "transfer_security_limits", ['- Какой лимит на переводы по СБП? — Бесплатно — до 100 000 ₽ в ме', '| Операция | Лимит по умолчанию |']),
    ("Не получается перевести 75000 ₽. Как мне увеличить лимит на переводы?",
     "transfer_security_limits", ['- Изменение лимитов, блокировка и разблокировка карт, оплата по Q']),
    ("Сколько обычно занимает доставка карты после перевыпуска? Заказал карту неделю назад, но статус в приложении не обновляется.",
     "card_reissue", ['- Сколько изготавливается новая карта? — Перевыпуск занимает 5–7 ', 'Чат поддержки доступен на демосайте: откройте «Главная» и нажмите']),
    ("Можно ли заказать доставку пластиковой карты курьером домой?",
     "card_delivery", ['- С доставкой курьером по адресу клиента (при наличии услуги в ре']),
    ("Деньги на банковском депозите застрахованы государством?",
     "deposit_insurance", ['Страхование вкладов: денежные средства физических лиц во вкладах ']),
])
def test_scoped_public_guide_uses_all_approved_sources(agent, text, topic, anchors):
    answer = agent.process(payload(text))
    assert answer.subcategory == topic
    assert answer.reply is not None
    assert len(answer.reply.sources) == len(anchors)
    assert all(source_text(ref).startswith(prefix) for ref, prefix in zip(answer.reply.sources, anchors))
    assert decide(answer, None, None, False).branch == "auto"


@pytest.mark.parametrize("text", [
    "Какой у меня сегодня лимит на переводы по СБП?",
    "Какой максимальный месячный лимит именно по СБП?",
    "Увеличьте лимит на переводы по СБП с моего счёта.",
    "Где сейчас моя карта и когда я смогу её забрать?",
    "Сколько обычно изготавливают и доставляют новую карту? Заказала на прошлой неделе, но статус в приложении не обновляется.",
    "Сколько обычно доставляют новую карту? Проверьте, где моя карта сейчас.",
    "Подскажите, как сохранить историю операций по карте за год именно в PDF.",
])
def test_public_guides_leave_uncovered_or_actual_client_tasks_for_review(agent, text):
    answer = agent.process(payload(text))
    assert answer.reply is None
    assert decide(answer, None, None, False).branch != "auto"


def test_agent_response_includes_explicit_entities(agent):
    answer = agent.process(payload("Проверьте статус перевода 12 500,50 рублей от 07.11.2026 с карты **** 3047."))
    assert answer.entities["amount_rub"] == 12500.5
    assert answer.entities["dates"] == ["2026-11-07"]
    assert answer.entities["card_tails"] == ["3047"]


def test_extraction_preserves_currencies_and_skips_invalid_date():
    entities = extract_entities("Суммы 1,2 тыс. руб. и 55 EUR. Даты 31.02.2026 и 2026-11-07.")
    assert entities == {
        "amounts": [{"value": 1200, "currency": "RUB"}, {"value": 55, "currency": "EUR"}],
        "dates": ["2026-11-07"],
    }


def test_extracts_currency_prefix_dates_and_only_masked_product_references():
    entities = extract_entities(
        "Зачислили USD 45.50 18 декабря 2026 года на счёт 40817***0921. "
        "Платёж с кредитки, последние 4 цифры: 0048, датирован 19.12.26. "
        "Номер заявки 1247. Ошибочная дата 31.11.2026."
    )
    assert entities == {
        "amounts": [{"value": 45.5, "currency": "USD"}],
        "dates": ["2026-12-18", "2026-12-19"],
        "account_tails": ["0921"],
        "card_tails": ["0048"],
    }


def test_paraphrased_faq_preserves_source(agent):
    answer = agent.process(payload("Мне нужен список движения по счёту, а именно выписка за октябрь."))
    assert answer.reply is not None
    assert answer.subcategory == "account_statement"
    assert [source_text(ref).startswith('- Как заказать выписку по счёту? — На демосайте историю операций ') for ref in answer.reply.sources] == [True]


def test_implicit_second_request_is_not_answered_automatically(agent):
    answer = agent.process(payload("Как скачать выписку по счёту? Ещё нужен лимит по карте."))
    assert answer.reply is None


@pytest.mark.parametrize("message", [
    "Удержат ли НДФЛ с процентов по срочному депозиту?",
    "Куда придут начисленные проценты по вкладу?",
])
def test_deposit_rate_faq_does_not_answer_tax_or_payout_question(agent, message):
    assert agent.process(payload(message)).reply is None


def test_short_followup_uses_last_client_topic_without_copying_entities(agent):
    request = payload("А где это найти?")
    request["history"] = [
        {"author": "client", "text": "Мне нужна выписка по счёту за 01.12.2026."},
        {"author": "agent", "text": "Уточните, что именно хотите найти."},
    ]
    answer = agent.process(request)
    assert answer.subcategory == "account_statement"
    assert answer.reply is not None
    assert answer.entities == {}


def test_context_does_not_override_new_operation(agent):
    request = payload("Закройте мой счёт и верните деньги.")
    request["history"] = [{"author": "client", "text": "Как заказать выписку по счёту?"}]
    answer = agent.process(request)
    assert answer.routing.first_queue == "HITL"
    assert answer.reply is None
    assert answer.operator_draft is not None and not answer.operator_draft.sources


def test_context_does_not_skip_over_operator_turn(agent):
    request = payload("А где это найти?")
    before = agent.process(request)
    request["history"] = [
        {"author": "client", "text": "Как заказать выписку по счёту?"},
        {"author": "operator", "text": "Для закрытия вклада ознакомьтесь с условиями договора."},
    ]
    assert agent.process(request) == before


@pytest.mark.parametrize("wrong_source", [False, True])
def test_source_verification_rejects_an_unsupported_draft(monkeypatch, wrong_source):
    question = "Как заказать выписку по счёту?"
    hits = load_knowledge_index().search(question, "account_statement", ("6.5", "8"))
    approved = next(hit.passage for hit in hits if hit.passage.answer_topic == "account_statement")
    draft = (Draft(approved.text, "source/knowledge#L1") if wrong_source
             else Draft("Выписка уже отправлена вам на почту.", approved.source))
    monkeypatch.setattr("agent.generation.generate_answer", lambda _question, _evidence: draft)
    assert verified_reply(question, hits, "account_statement") is None


@pytest.mark.parametrize(("text", "queue", "branch"), [
    ("Курьер не приехал в согласованное окно. Уточните, что с доставкой моей карты.", "L2", "l2"),
    ("Как я могу вернуть свои деньги?", "L2", "l2"),
    ("Верните мои деньги.", "HITL", "escalated"),
    ("С карты списали деньги, операцию не совершал.", "HITL", "escalated"),
    ("Добрый день! Ничего не получается. Помогите, пожалуйста.", "L2", "l2"),
])
def test_backend_policy_uses_routing_result(agent, text, queue, branch):
    answer = agent.process(payload(text))
    assert answer.routing is not None and answer.routing.first_queue == queue
    assert answer.reply is None
    assert decide(answer, None, None, False).branch == branch


def test_review_after_l2_retains_reason(agent):
    answer = agent.process(payload(
        "Перевод в обработке. Проверьте статус, если деньги не ушли получателю, верните сумму на мой счёт."
    ))
    assert answer.routing is not None and answer.routing.requires_hitl_review
    decision = decide(answer, None, None, False)
    assert (decision.branch, decision.reason) == ("l2", "check_transfer_status")
