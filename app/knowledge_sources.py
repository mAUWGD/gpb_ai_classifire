"""Resolve only the knowledge passages already cited in a client's answer."""

from functools import lru_cache
import hashlib
import re
from pathlib import Path

from .config import KNOWLEDGE_BASE_PATH
from .pipeline.masking import mask_pii

_ANCHOR = re.compile(r"source/knowledge_base\.md#L([1-9]\d{0,6})(?:-L([1-9]\d{0,6}))?")


@lru_cache(maxsize=2)
def _read_version(path: Path, _modified: int, _size: int) -> tuple[str, list[str]]:
    content = path.read_bytes()
    return hashlib.sha256(content).hexdigest(), content.decode("utf-8").splitlines()


def _knowledge() -> tuple[str | None, list[str]]:
    path = Path(KNOWLEDGE_BASE_PATH)
    try:
        stat = path.stat()
        return _read_version(path, stat.st_mtime_ns, stat.st_size)
    except (OSError, UnicodeError):
        return None, []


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
    return _knowledge()[0]


def citation_text(reference: str, version: str | None) -> str | None:
    match = _ANCHOR.fullmatch(reference)
    if not match or not version:
        return None
    current_version, lines = _knowledge()
    if version != current_version:
        return None
    first = int(match[1])
    last = int(match[2] or first)
    if not first <= last < first + 100:
        return None
    if last > len(lines):
        return None

    section = next((line.lstrip("# ") for line in reversed(lines[:first]) if line.startswith(("# ", "## "))), "База знаний")
    edition = [line.strip() for line in lines[:20] if "Редакция " in line or "вступает в силу" in line][:3]
    excerpt = "\n".join(lines[first - 1:last])
    return mask_pii("\n".join([section, *edition, f"Строки {first}–{last}", "", excerpt])) + "\n"
