"""Resolve only the knowledge passages already cited in a client's answer."""

import re

from .config import KNOWLEDGE_BASE_PATH
from .pipeline.masking import mask_pii
from routing.knowledge_documents import load_knowledge

_ANCHOR = re.compile(r"source/knowledge#L([1-9]\d{0,6})(?:-L([1-9]\d{0,6}))?")


def _knowledge():
    try:
        return load_knowledge(KNOWLEDGE_BASE_PATH)
    except (OSError, ValueError):
        return None


def citeable_sources(references: list[str]) -> list[str]:
    sources = []
    for reference in dict.fromkeys(references):
        anchor = _ANCHOR.fullmatch(reference)
        if anchor:
            first = int(anchor[1])
            last = int(anchor[2] or first)
            if first <= last < first + 100:
                sources.append(reference)
    return sources


def knowledge_version() -> str | None:
    knowledge = _knowledge()
    return knowledge.version if knowledge else None


def citation_text(reference: str, version: str | None) -> str | None:
    match = _ANCHOR.fullmatch(reference)
    if not match or not version:
        return None
    knowledge = _knowledge()
    if not knowledge or version != knowledge.version:
        return None
    lines = knowledge.text.splitlines()
    first = int(match[1])
    last = int(match[2] or first)
    if not first <= last < first + 100:
        return None
    if last > len(lines):
        return None

    section = next((line.lstrip("# ") for line in reversed(lines[:first]) if line.startswith(("# ", "## "))), "База знаний")
    edition = [line.strip() for line in lines[:20] if "Редакция " in line or "вступает в силу" in line][:3]
    excerpt = "\n".join(lines[first - 1:last])
    origins = list(dict.fromkeys(knowledge.origins[first - 1:last]))
    return mask_pii("\n".join([section, *edition, *origins, "", excerpt])) + "\n"
