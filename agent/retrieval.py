"""Local retrieval over numbered sections of the knowledge base."""

import re
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import FeatureUnion

from agent.public_guides import GUIDE_TOPICS, PUBLIC_GUIDES, PublicGuide, guide_for
from routing.knowledge_documents import load_knowledge
from routing.knowledge_taxonomy import normalize_topic_text


# Customer-facing answers eligible for automatic delivery.
FAQ_TOPICS = {
    "какая ставка по вкладу": "deposit_rates",
    "как узнать дату и сумму платежа по кредиту": "loan_payment_schedule",
    "как заказать выписку по счету": "account_statement",
    "что такое льготный период по кредитной карте": "credit_card_grace_period",
    "чем виртуальная карта отличается от обычной": "virtual_card",
    "приложение не работает / не запускается. что делать": "app_launch_failure",
    "не приходит код из sms. как войти": "sms_login_code",
}
PUBLIC_PARAGRAPHS = {
    ("6.1", "Демонстрационный сайт открывается"): (
        "digital_channels", "Демосайт в браузере, навигация, главная, платежи, каталог. Какие сервисы доступны онлайн?",
    ),
    ("6.8", "Чат поддержки доступен"): (
        "support_channels", "Где найти чат поддержки на демосайте и как связаться с поддержкой?",
    ),
}
# These sections contain customer-facing documentation. Internal operating
# procedures, regulatory guidance and worked examples may not be sent to a model.
PUBLIC_REFERENCE_SECTIONS = frozenset({
    "2.1", "2.2", "2.3", "2.4", "2.6", "2.7", "2.8",
    "3.1", "3.2", "3.3", "3.4", "3.6", "3.7",
    "4.1", "4.2", "4.3", "4.4", "4.5", "4.6", "4.7", "4.8",
    "5.1", "5.2", "5.3", "5.6", "5.7", "5.8",
    "6.1", "6.2", "6.4", "6.5", "6.6", "6.7", "6.8",
})
_HEADING = re.compile(r"^#{2,4}\s+(\d+(?:\.\d+)*)\.\s+(.+)$")
_WORKED_EXAMPLE = re.compile(r"(?:^|\()\s*учебный пример\b|\bпример для вклада\b", re.I)
_TABLE_HEADER = re.compile(r"^(\|[^\n]+)\n\|\s*:?-+")
_DEPOSIT_QUERY_FORMS = re.compile(r"\bставк\w*\b|\bвклад\w*\b|\bдепозит\w*\b")
_ABROAD_FORMS = re.compile(r"\b(?:за границ\w*|за рубеж\w*)\b")
_TOPUP_FORMS = re.compile(
    r"\b(?:пополн\w*|добав\w*\s+(?:деньг\w*|средств\w*)|(?:дополнительн\w*|нов\w*)\s+взнос\w*)\b",
)
_QUESTION_PARTS = re.compile(
    r"(?<=[?!;])\s+|(?<!\d)\.\s+|\s+(?:и|или)\s+(?=(?:как|где|куда|когда|"
    r"како\w*|(?:\w+\s+){1,2}ли)\b)", re.I,
)


_ANSWER_CONCEPTS = {
    "deposit_rates": (r"вклад|депозит", r"ставк|процент|доходност"),
    "loan_payment_schedule": (r"кредит(?!к)|заем|займ|ипотек", r"график|(?:дат[ауые]|когда|следующ)\w*.{0,55}(?:платеж|взнос|спиш|вносить)|(?:платеж|взнос).{0,35}(?:дат[ауые]|когда|следующ)"),
    "account_statement": (r"\bсчет\w*\b|(?:заказать|получить|скачать|нужна) выписк", r"выписк|истори\w*\s+(?:операц|движен)"),
    "credit_card_grace_period": (r"кредитк|кредитн\w+\s+карт", r"льготн\w+\s+период|грейс|беспроцент|без (?:начисления |уплаты )?процент"),
    "virtual_card": (r"виртуальн\w+\s+карт|цифров\w+\s+карт|карт\w*\s+без пластик", r"отлича|разниц|платить|оплат|покупк|носител|без пластик|для чего"),
    "digital_channels": (r"\bдбо\b|приложени|личн\w+\s+кабинет|интернет[ -]банк|сайт|браузер|онлайн|удаленно|без визита", r"какие\s+(?:сервис|услуг|функци)|что (?:можно|доступно)|какие\s+операц|возможност"),
    "support_channels": (r"поддержк|консультант|служб\w+\s+помощ|сотрудник\w*\s+банк", r"чат|куда\s+напис|где\s+напис|как\s+связаться|как\s+написать"),
    "app_launch_failure": (r"приложени|мобильн\w+\s+банк|сайт|страниц\w*", r"не запуска|не открыва|перестал\w*\s+запуска|вылета|завис|белый экран|сразу закрыва"),
    "sms_login_code": (r"\b(?:sms|смс)\b|код\w*\s+(?:для\s+)?вход", r"не (?:приход|пришел|поступ|получ)|нет кода",
                       r"\bвход|войти|интернет[ -]банк|авторизац|^(?:мне )?не приходит (?:смс|sms)[ -]код[.!? ]*$"),
    "login_error_outage": (r"техническ\w+\s+(?:работ|ошибк)|техработ|повторите позже", r"вход|войти|авторизац"),
}
_ANSWER_PATTERNS = {topic: tuple(re.compile(pattern) for pattern in patterns)
                    for topic, patterns in _ANSWER_CONCEPTS.items()}
ANSWER_TOPICS = frozenset(_ANSWER_PATTERNS) | GUIDE_TOPICS
_TECH_SUPPORT = {"app_launch_failure", "sms_login_code", "login_error_outage"}
_SYMPTOMS = re.compile(r"\b(?:не (?:вижу|могу|пришел|работает|получается)|не начисл\w*)\b")
_OTHER_DEPOSIT_QUESTIONS = re.compile(
    r"\b(?:налог|ндфл|начислен|выплат|перечисл|переводят|капитализац|пролонгац|страхован)\w*",
)
_MISSING_FROM_PUBLIC_FAQ = {
    "deposit_rates": re.compile(
        r"\b(?:выгоднее|лучше (?:открыть|выбрать)|какой вклад выбрать|частичн\w+\s+сняти\w*|"
        r"ставк\w*.{0,85}(?:на\s+\d+|для\s+разных\s+сроков)|(?:назвать|назовите)\s+действующ\w+)\b",
    ),
    "account_statement": re.compile(r"\b(?:печат\w*|штамп\w*|виз[ауые]|визов\w*|консуль\w*|посольств\w*)\b"),
}
_PERSONAL_PAYMENT = re.compile(r"\b(?:мо(?:й|я|ю|его|ему|ей)|у меня|сколько я)\b")
_PAYMENT_SELF_SERVICE = re.compile(r"\b(?:где|как|в каком разделе)\b.{0,55}\b(?:посмотр|провер|най|узна|увид|загруз|откр|доступ)\w*")
_OUTSIDE_FAQ = re.compile(
    r"\b(?:личн\w+ ставк\w*|точн\w+ ставк\w*|индивидуальн\w+|просроч\w*|досроч\w*|"
    r"почему|обновить|"
    r"на (?:почту|email)|чуж\w+|другого человека|подключить|закрыть|разблокировать|"
    r"(?:мне|на мой счет).{0,30}\b(?:начисл|зачисл|спис(?:ал|ан|ыва|ат)|спиш)\w*|"
    r"(?:начисл|зачисл|спис(?:ал|ан|ыва|ат)|спиш)\w*.{0,30}\b(?:мне|на мой счет))\b",
)


def outside_public_faq(question: str, topic: str | None = None) -> bool:
    text = normalize_topic_text(question)
    if _OUTSIDE_FAQ.search(text):
        return True
    guide = guide_for(text, topic) if topic in GUIDE_TOPICS else None
    if re.search(r"\bизменить\b", text) and guide != "transfer_limit_setup":
        return True
    if guide is not None:
        return False
    if topic in GUIDE_TOPICS and topic not in _ANSWER_PATTERNS:
        return True
    if topic in _TECH_SUPPORT:
        problems = {name for name in _TECH_SUPPORT if all(p.search(text) for p in _ANSWER_PATTERNS[name])}
        return problems != {topic}
    if _SYMPTOMS.search(text):
        return True
    if needs_nonpublic_information(text, topic):
        return True
    if topic == "deposit_rates":
        return bool(_OTHER_DEPOSIT_QUESTIONS.search(text))
    return False


def needs_nonpublic_information(normalized_text: str, topic: str | None) -> bool:
    missing = _MISSING_FROM_PUBLIC_FAQ.get(topic)
    if missing and missing.search(normalized_text):
        return True
    return bool(topic == "loan_payment_schedule" and _PERSONAL_PAYMENT.search(normalized_text)
                and not _PAYMENT_SELF_SERVICE.search(normalized_text))


def search_question(route):
    text = route["normalized_text"]
    if route["safety"].get("pii_types"):
        text = re.sub(r"\s*(?:(?:телефон|тел\.|почта|e-?mail)[: ]+)?\[REDACTED:(?:email|phone)\][. ]*$",
                      "", text, flags=re.I)
    return text


def matching_answer_topic(question: str) -> str | None:
    """Find one supported public FAQ intent with both product and question evidence."""
    text = normalize_topic_text(question)
    found = {topic for topic, patterns in _ANSWER_PATTERNS.items() if all(pattern.search(text) for pattern in patterns)}
    found.update(topic for topic in GUIDE_TOPICS if guide_for(text, topic) is not None)
    eligible = {topic for topic in found if not outside_public_faq(text, topic)}
    return next(iter(eligible)) if len(eligible) == 1 else None


def _search_text(text: str) -> str:
    normalized = _ABROAD_FORMS.sub("за рубежом", normalize_topic_text(text))
    normalized = _TOPUP_FORMS.sub("пополнение", normalized)
    return _DEPOSIT_QUERY_FORMS.sub(
        lambda match: "ставка" if match[0].startswith("ставк") else "вклад", normalized
    )


@dataclass(frozen=True)
class Passage:
    section: str
    source: str
    text: str
    search_text: str
    answer_topic: str | None = None
    related_sources: tuple[str, ...] = ()
    guide: str | None = None
    worked_example: bool = False


@dataclass(frozen=True)
class Hit:
    passage: Passage
    similarity: float
    matches_answer_intent: bool = False


def _login_outage_guide(lines: dict[tuple[str, str], int]) -> Passage | None:
    """Combine documented next steps and support channels as one public answer."""
    for (section, line), number in lines.items():
        if section == "6.4" and line.startswith("| Ошибка входа «технические работы» |"):
            help_step = next(((text, n) for (sec, text), n in lines.items()
                              if sec == "6.4" and text.startswith("Если ничего не помогло — напишите в чат поддержки")), None)
            if help_step is None:
                return None
            tip, tip_number = help_step
            source = "source/knowledge#L"
            answer = "\n\n".join((line.split("|")[2].strip(), tip))
            return Passage("6.4", f"{source}{number}", answer, "Техническая ошибка входа, повторите позже",
                           "login_error_outage", (f"{source}{tip_number}",))
    return None


def _assemble_guide(key: str, guide: PublicGuide, lines: dict[tuple[str, str], int], document: list[str]) -> Passage | None:
    fragments = []
    sources = []
    for excerpt in guide.excerpts:
        start = next((n for (section, line), n in lines.items()
                      if section == excerpt.section and line.startswith(excerpt.starts_with)), None)
        if start is None:
            return None
        end = start
        if excerpt.table_column:
            for line_number, line in enumerate(document[start - 1:], start):
                if not line.strip().startswith("|"):
                    break
                end = line_number
        elif excerpt.ends_with is not None:
            end = next((n for (section, line), n in lines.items()
                        if section == excerpt.section and n >= start and line.startswith(excerpt.ends_with)), None)
            if end is None:
                return None
        text = "\n".join(line.strip() for line in document[start - 1:end])
        if excerpt.faq:
            text = text.partition(" — ")[2]
        if excerpt.table_column:
            rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in text.splitlines()]
            if len(rows) < 3 or excerpt.table_column not in rows[0] or any(len(row) != len(rows[0]) for row in rows):
                return None
            column = rows[0].index(excerpt.table_column)
            items = [row[column] for row in rows[2:] if row[column]]
            if not items:
                return None
            text = guide.search_text + "\n\n" + "\n".join(f"• {item}" for item in items)
        if not text:
            return None
        fragments.append(text)
        sources.append(f"source/knowledge#L{start}" + (f"-L{end}" if end > start else ""))
    if key == "history_export":
        if ("демонстрационные операции" not in fragments[0] or "скачать документ напрямую на сайте нельзя" not in fragments[1]):
            return None
        fragments = ["На демосайте откройте «История» или «Мой профиль» → «Все операции». "
                     "Там показаны демонстрационные операции. Получить полную историю реальной карты за выбранный "
                     "период и скачать её в PDF на сайте нельзя. Запросите выписку за нужный период "
                     "через «Главная» → «Чат поддержки»."]
    return Passage(guide.excerpts[0].section, sources[0], guide.answer or "\n\n".join(fragments), guide.search_text,
                   guide.topic, tuple(sources[1:]), key)


def _passages(document: str) -> list[Passage]:
    passages = []
    section = title = ""
    block: list[tuple[int, str]] = []
    guide_lines: dict[tuple[str, str], int] = {}
    worked_example = False
    example_intro: tuple[int, str] | None = None

    def flush() -> None:
        if block:
            start, end = block[0][0], block[-1][0]
            text = "\n".join(line for _, line in block)
            source = f"source/knowledge#L{start}" + (f"-L{end}" if end != start else "")
            approved = next((meta for (section_id, prefix), meta in PUBLIC_PARAGRAPHS.items()
                             if section_id == section and text.startswith(prefix)), None)
            if approved:
                topic, question = approved
                passages.append(Passage(section, source, text, question, topic))
            else:
                related = ()
                if example_intro and not worked_example and text.startswith("Обратите внимание:"):
                    intro_line, intro_text = example_intro
                    text = f"{intro_text}\n{text}"
                    related = (f"source/knowledge#L{intro_line}",)
                passages.append(Passage(section, source, text, f"{title} {text}",
                                        related_sources=related, worked_example=worked_example))
            block.clear()

    document_lines = document.splitlines()
    for number, line in enumerate(document_lines, start=1):
        heading = _HEADING.match(line)
        if heading:
            flush()
            section, title = heading.groups()
            worked_example = False
            example_intro = None
            continue
        if _WORKED_EXAMPLE.search(line):
            flush()
            worked_example = True
            example_intro = (number, line.strip())
        elif worked_example and line.startswith("Обратите внимание"):
            flush()
            worked_example = False
        guide_lines[(section, line.strip())] = number
        if not section or not line.strip() or line.strip() == "---" or line.startswith("**"):
            flush()
            continue
        if section == "8" and line.startswith("- "):
            question, separator, answer = line[2:].partition(" — ")
            if separator and answer:
                flush()
                key = normalize_topic_text(question).rstrip("?!. ")
                passages.append(Passage(section, f"source/knowledge#L{number}", answer, question,
                                        FAQ_TOPICS.get(key)))
                continue
        # Keep normal-size tariff tables with their headers when reading DOCX.
        is_table = line.startswith("|")
        previous_table = bool(block and block[-1][1].startswith("|"))
        if block and (is_table != previous_table or len(block) >= (25 if is_table else 5)):
            flush()
        block.append((number, line.strip()))
    flush()
    outage = _login_outage_guide(guide_lines)
    if outage:
        passages.append(outage)
    for key, guide in PUBLIC_GUIDES.items():
        passage = _assemble_guide(key, guide, guide_lines, document_lines)
        if passage is not None:
            passages.append(passage)
    return passages


class KnowledgeIndex:
    def __init__(self, document: str, additional_public_sections=()) -> None:
        self.public_sections = PUBLIC_REFERENCE_SECTIONS | frozenset(additional_public_sections)
        self.passages = _passages(document)
        self.public_indices = [
            i for i, passage in enumerate(self.passages)
            if passage.section in self.public_sections and passage.guide is None and not passage.worked_example
        ]
        public = set(self.public_indices)
        self.public_neighbors = [
            (i, i + 1) for i in self.public_indices
            if i + 1 in public and self.passages[i].section == self.passages[i + 1].section
        ]
        self.vectorizer = FeatureUnion([
            ("words", TfidfVectorizer(ngram_range=(1, 2))),
            ("characters", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5))),
        ])
        self.vectors = self.vectorizer.fit_transform(
            [_search_text(passage.search_text) for passage in self.passages]
        )
        table_headers = {
            i: self.passages[i].search_text.partition(self.passages[i].text)[0] + header[1]
            for i in self.public_indices if (header := _TABLE_HEADER.match(self.passages[i].text))
        }
        self.public_table_indices = list(table_headers)
        self.public_table_vectors = (
            self.vectorizer.transform([_search_text(header) for header in table_headers.values()])
            if table_headers else None
        )

    def search(self, question: str, subcategory: str, sections: tuple[str, ...], limit: int = 6) -> list[Hit]:
        if limit <= 0:
            return []
        query = self.vectorizer.transform([_search_text(question)])
        # The word and character vectors are each L2-normalized.
        scores = (self.vectors @ query.T).toarray().ravel() / 2
        ranked = np.argsort(-scores, kind="stable")
        selected_guide = guide_for(question, subcategory)
        approved = matching_answer_topic(question) == subcategory
        preferred = []
        hits = []
        for index in ranked:
            passage = self.passages[index]
            if passage.guide is not None and passage.guide != selected_guide:
                continue
            if approved and passage.answer_topic == subcategory:
                preferred.append(Hit(passage, float(scores[index]), matches_answer_intent=True))
                continue
            if len(hits) < limit and scores[index] > 0 and (passage.section in sections or passage.answer_topic == subcategory):
                hits.append(Hit(passage, float(scores[index])))
            if len(hits) == limit and (preferred or not approved):
                break
        return (preferred + hits)[:limit]

    def search_public(
        self, question: str, sections: tuple[str, ...] | None, limit: int = 12, *, answer_topic: str | None = None,
    ) -> list[Passage]:
        if limit <= 0:
            return []
        parts = [part for part in _QUESTION_PARTS.split(question) if len(part.split()) >= 3]
        queries = self.vectorizer.transform(list(map(_search_text, dict.fromkeys((question, *parts)))))
        similarities = (self.vectors @ queries.T).toarray() / 2
        scores = np.maximum(similarities[:, 0], 0.85 * similarities.max(axis=1))
        if self.public_table_vectors is not None:
            header_scores = (self.public_table_vectors @ queries.T).toarray() / 2
            scores[self.public_table_indices] = np.maximum(
                scores[self.public_table_indices], 0.85 * header_scores.max(axis=1),
            )
        contextual = scores.copy()
        # A heading or introduction often matches the question while the facts sit in an adjacent list or table.
        for left, right in self.public_neighbors:
            contextual[left] = max(contextual[left], 0.80 * scores[right])
            contextual[right] = max(contextual[right], 0.80 * scores[left])
        # A routed topic is a ranking hint. A mistaken or incomplete topic must not hide a public source.
        preferred = frozenset(sections or ())
        minimum_score = 0.04 if preferred else 0.07
        matches = [
            (float(contextual[i]) + (0.04 if self.passages[i].section in preferred else 0), i)
            for i in self.public_indices if contextual[i] >= minimum_score
        ]
        matches.sort(key=lambda hit: hit[0], reverse=True)
        # A topic supplied by the LLM can open its approved customer-facing guides
        # directly, without running the local FAQ topic classifier a second time.
        approved = [i for i, passage in enumerate(self.passages)
                    if answer_topic is not None and passage.answer_topic == answer_topic and not passage.worked_example]
        approved.sort(key=lambda i: -float(contextual[i]))
        indices = list(dict.fromkeys([*approved, *(i for _, i in matches)]))
        return [self.passages[i] for i in indices[:limit]]


@lru_cache(maxsize=1)
def load_knowledge_index() -> KnowledgeIndex:
    knowledge = load_knowledge()
    return KnowledgeIndex(knowledge.text, knowledge.additional_public_sections)
