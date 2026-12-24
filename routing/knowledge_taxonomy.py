"""Resolve customer topics against a catalog anchored to the knowledge base."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

try:
    from .clean import clean_text
    from .information_intent import information_intent
    from .knowledge_catalog import CATALOG, DOMAINS
    from .knowledge_matcher import match_topic
    from .routing_policy import has_hardship_context, is_fraud_prevention_question, is_unspecified_failure
except ImportError:
    from clean import clean_text
    from information_intent import information_intent
    from knowledge_catalog import CATALOG, DOMAINS
    from knowledge_matcher import match_topic
    from routing_policy import has_hardship_context, is_fraud_prevention_question, is_unspecified_failure


KNOWLEDGE_PATH = Path(__file__).resolve().parent.parent / "source" / "knowledge_base.md"
CATALOG_REPORT = Path(__file__).resolve().parent / "reports" / "knowledge_taxonomy.md"
_HEADING = re.compile(r"^#{2,4}\s+(\d+(?:\.\d+)*)\.\s+(.+)$")


@dataclass(frozen=True)
class Topic:
    domain: str
    category: str
    category_title: str
    id: str
    title: str
    sections: tuple[str, ...]
    patterns: tuple[re.Pattern, ...]
    priority: int


TOPICS = tuple(
    Topic(domain, category, title, topic_id, topic_title, sections,
          tuple(re.compile(pattern, re.IGNORECASE) for pattern in patterns), priority)
    for domain, category, title, topics in CATALOG
    for topic_id, topic_title, sections, patterns, priority in topics
)
TOPICS_BY_ID = {topic.id: topic for topic in TOPICS}
KNOWLEDGE_CATEGORIES = frozenset(category for _, category, _, _ in CATALOG)
KNOWLEDGE_SUBCATEGORIES = frozenset(TOPICS_BY_ID)
_MATCH_ORDER = sorted(TOPICS, key=lambda topic: (topic.priority, len(topic.patterns)), reverse=True)
_BROAD_RULES = {"cash_loan", "loan_rates", "deposit_rates", "digital_channels", "support_channels"}


@lru_cache(maxsize=1)
def source_sections() -> dict[str, dict]:
    """Resolve human-readable section names and line references from Markdown."""
    sections = {}
    for line_number, line in enumerate(KNOWLEDGE_PATH.read_text(encoding="utf-8").splitlines(), start=1):
        heading = _HEADING.match(line)
        if heading:
            section, title = heading.groups()
            sections[section] = {
                "section": section,
                "title": title,
                "document": "source/knowledge_base.md",
                "line": line_number,
            }
    expected = {section for topic in TOPICS for section in topic.sections}
    missing = expected - sections.keys()
    if missing:
        raise ValueError(f"Missing knowledge base sections: {sorted(missing)}")
    if len(TOPICS_BY_ID) != len(TOPICS) or len(KNOWLEDGE_CATEGORIES) != len(CATALOG):
        raise ValueError("Duplicate IDs in the knowledge base taxonomy")
    return sections


def normalize_topic_text(text: str) -> str:
    return clean_text(text, collapse_repeats=False).casefold().replace("ё", "е")


def classify_knowledge(text: str) -> dict | None:
    """Use specific rules, then compare paraphrases of the documented topics."""
    text = normalize_topic_text(text)
    if is_unspecified_failure(text):
        return None
    scope = information_intent(text)
    if scope:
        rule = TOPICS_BY_ID["loan_rates" if scope == "loan_catalog" else "digital_channels"]
    else:
        rule = next((topic for topic in _MATCH_ORDER if all(p.search(text) for p in topic.patterns)), None)
    if has_hardship_context(text) and (rule is None or rule.domain == "loans" and rule.id != "credit_holidays"):
        rule = TOPICS_BY_ID["loan_restructuring"]
    if rule and rule.id == "social_engineering" and is_fraud_prevention_question(text):
        rule = TOPICS_BY_ID["transfer_safety"] if "перевод" in text else TOPICS_BY_ID["credentials_safety"]
    topic = rule
    method = "catalog_rule"
    if rule is None or (not scope and rule.id in _BROAD_RULES):
        match = match_topic(text)
        if match:
            topic_id, score, margin = match
            candidate = TOPICS_BY_ID[topic_id]
            if rule is None or (candidate != rule and score >= 0.54 and margin >= 0.04
                                and (candidate.domain == rule.domain or rule.id in {"digital_channels", "support_channels"})):
                topic = candidate
                method = "example_similarity"

    if topic is None:
        return None
    sections = source_sections()
    return {
        "domain": topic.domain,
        "domain_title": DOMAINS[topic.domain][0],
        "category": topic.category,
        "category_title": topic.category_title,
        "subcategory": topic.id,
        "subcategory_title": topic.title,
        "sources": [sections[section].copy() for section in topic.sections],
        "match_method": method,
        **({"information_intent": scope} if scope else {}),
    }


def write_catalog_report() -> Path:
    sections = source_sections()
    lines = [
        "# Таксономия клиентских тем из базы знаний",
        "",
        f"Направлений — {len(DOMAINS)}, категорий — {len(CATALOG)}, подкатегорий — {len(TOPICS)}.",
        "",
        "Клиентские темы извлечены из `source/knowledge_base.md`. FAQ дополняет основное описание; "
        "редакционные сведения, SLA, внутренние инструкции и шаблоны ответов не выделены в клиентские классы.",
        "",
        "В результате классификации `category` и `subcategory` относятся к этому каталогу. "
        "Маршрут выбирается по этим темам и проверкам риска. Старые метки датасета хранятся "
        "в сравнительном отчёте и не участвуют в выборе очереди.",
    ]
    for domain, (domain_title, _) in DOMAINS.items():
        lines.extend(("", f"## {domain_title}", "", "| Категория | Подкатегория | База знаний |", "|---|---|---|"))
        for topic in TOPICS:
            if topic.domain != domain:
                continue
            refs = ", ".join(
                f"[§{section}. {sections[section]['title']}](../../source/knowledge_base.md#L{sections[section]['line']})"
                for section in topic.sections
            )
            lines.append(f"| {topic.category_title} (`{topic.category}`) | {topic.title} (`{topic.id}`) | {refs} |")
    CATALOG_REPORT.parent.mkdir(parents=True, exist_ok=True)
    CATALOG_REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return CATALOG_REPORT


if __name__ == "__main__":
    write_catalog_report()
    print(f"Categories: {len(CATALOG)}; subcategories: {len(TOPICS)}")
