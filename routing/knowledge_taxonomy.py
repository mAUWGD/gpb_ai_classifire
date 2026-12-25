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
    from .routing_policy import is_unspecified_failure
except ImportError:
    from clean import clean_text
    from information_intent import information_intent
    from knowledge_catalog import CATALOG, DOMAINS
    from knowledge_matcher import match_topic
    from routing_policy import is_unspecified_failure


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


def safety_topic_evidence(text: str, eligible: set[str]) -> tuple[Topic, ...]:
    """Find documented evidence for safety and human-review rules only."""
    text = normalize_topic_text(text)
    return tuple(topic for topic in _MATCH_ORDER if topic.id in eligible
                 and all(pattern.search(text) for pattern in topic.patterns))


def classify_knowledge(text: str) -> dict | None:
    """Select category and subcategory using the semantic example index."""
    text = normalize_topic_text(text)
    if is_unspecified_failure(text):
        return None
    scope = information_intent(text)
    match = match_topic(text)
    if match is None:
        return None
    topic_id, score, margin = match
    topic = TOPICS_BY_ID[topic_id]
    sections = source_sections()
    return {
        "domain": topic.domain,
        "domain_title": DOMAINS[topic.domain][0],
        "category": topic.category,
        "category_title": topic.category_title,
        "subcategory": topic.id,
        "subcategory_title": topic.title,
        "sources": [sections[section].copy() for section in topic.sections],
        "match_method": "semantic_similarity",
        "match_score": score,
        "match_margin": margin,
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
