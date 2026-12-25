"""Hybrid public retrieval with explicit document and applicability metadata."""
from collections import Counter
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
import math
import re
from threading import Lock
from time import monotonic

import numpy as np

from agent.retrieval import Passage, load_knowledge_index
from routing.knowledge_documents import load_knowledge
from routing.knowledge_taxonomy import TOPICS_BY_ID, normalize_topic_text


@dataclass(frozen=True)
class Evidence:
    passage: Passage
    version: str
    effective_from: date
    product_scope: str
    conditions: tuple[str, ...]


def tokens(text):
    return re.findall(r"[а-яa-z0-9]+", normalize_topic_text(text))


@lru_cache(maxsize=1)
def document():
    return load_knowledge().text.splitlines()


@lru_cache(maxsize=1)
def structured_tables():
    """Keep headers and tariff rows together; preserve exact source boundaries."""
    lines = document()
    tables = []
    section = ""
    i = 0
    while i < len(lines):
        heading = re.match(r"^#{2,4}\s+(\d+(?:\.\d+)*)\.", lines[i])
        if heading:
            section = heading[1]
        if lines[i].startswith("|"):
            start = i
            while i < len(lines) and lines[i].startswith("|"):
                i += 1
            if i - start >= 3 and section in {"2.2", "2.3", "3.2", "3.7", "4.1", "5.2"}:
                # The second table in 3.2 is a worked example.
                if section == "3.2" and not lines[start].startswith("| Вклад |"):
                    continue
                block = "\n".join(lines[start:i])
                intro = next((lines[j] for j in range(start - 1, max(-1, start - 4), -1) if lines[j].strip()), "")
                tables.append(Passage(section, f"source/knowledge#L{start + 1}-L{i}",
                                      block, intro + "\n" + block))
            continue
        i += 1
    return tuple(tables)


def metadata():
    knowledge = load_knowledge()
    if not knowledge.edition or not knowledge.effective:
        raise ValueError("Unknown knowledge document version/date")
    d, m, y = map(int, knowledge.effective.split("."))
    return knowledge.edition, date(y, m, d)


def line_source(prefix):
    """Resolve an exact source line and its original contents."""
    for i, line in enumerate(document(), 1):
        if line.startswith(prefix):
            return f"source/knowledge#L{i}", line
    # Word list formatting and punctuation may differ from the expected label.
    # Require a unique normalized prefix and still return the original evidence.
    def label(value):
        return re.sub(r"[\s:.;]+", " ", value.lstrip("- •*").casefold().replace("ё", "е")).strip()
    expected = label(prefix)
    if expected:
        matches = [(i, line) for i, line in enumerate(document(), 1)
                   if label(line).startswith(expected)]
        if len(matches) == 1:
            i, line = matches[0]
            return f"source/knowledge#L{i}", line
    raise ValueError("Knowledge condition missing")


def source_text(source: str):
    match = re.fullmatch(r"source/knowledge#L(\d+)(?:-L(\d+))?", source)
    if not match:
        raise ValueError("Unknown document reference")
    start, end = int(match[1]), int(match[2] or match[1])
    lines = document()
    if not 1 <= start <= end <= len(lines):
        raise ValueError("Reference outside document")
    return "\n".join(lines[start - 1:end])


def table_rows(header):
    """Return original header and complete cells with row-level references."""
    lines = document()
    start = lines.index(header)
    columns = [cell.strip() for cell in header.strip("|").split("|")]
    for i in range(start + 2, len(lines)):
        if not lines[i].startswith("|"):
            break
        values = [cell.strip() for cell in lines[i].strip("|").split("|")]
        if len(values) != len(columns):
            raise ValueError("Malformed tariff table")
        yield dict(zip(columns, values)), f"source/knowledge#L{start + 1}-L{i + 1}"


class HybridSearch:
    def __init__(self):
        self.index = load_knowledge_index()
        self.passages = [self.index.passages[i] for i in self.index.public_indices] + list(structured_tables())
        self.counts = [Counter(tokens(p.search_text)) for p in self.passages]
        self.lengths = [sum(count.values()) for count in self.counts]
        self.average = sum(self.lengths) / max(1, len(self.lengths))
        frequencies = Counter(word for count in self.counts for word in count)
        self.idf = {word: math.log(1 + (len(self.counts) - n + .5) / (n + .5))
                    for word, n in frequencies.items()}
        self.dense = None
        self.lock = Lock()
        self.dense_retry_at = 0.0

    def warm(self, embed):
        """Build the corpus index once in bounded batches on the existing encoder."""
        with self.lock:
            if self.dense is None:
                try:
                    texts = [p.search_text[:4000] for p in self.passages]
                    chunks = [embed(texts[start:start + 16]) for start in range(0, len(texts), 16)]
                    vectors = np.concatenate(chunks, axis=0)
                    if vectors.shape[0] != len(texts) or not np.isfinite(vectors).all():
                        raise ValueError("Invalid dense corpus")
                    self.dense = vectors
                    self.dense_retry_at = 0.0
                except (RuntimeError, ValueError, OSError):
                    self.dense_retry_at = monotonic() + 60
                    raise

    def search(self, question, topic, *, embed=None, expanded=False, as_of=None):
        version, effective = metadata()
        if as_of and as_of < effective:
            return []
        scope = TOPICS_BY_ID.get(topic)
        sections = set(scope.sections) if scope else set()
        search_sections = sections.copy()
        if expanded and scope:
            search_sections.update(section for candidate in TOPICS_BY_ID.values()
                                   if candidate.domain == scope.domain for section in candidate.sections)
        query = [question]
        if scope:
            query.append(f"{question} {scope.title}")
            if expanded:
                query.append(f"{scope.category_title} {scope.title} условия ограничения исключения тариф")
        ranks = np.zeros(len(self.passages))
        for variant in query:
            words = set(tokens(variant))
            bm25 = []
            for counts, length in zip(self.counts, self.lengths):
                norm = 1.2 * (.25 + .75 * length / self.average)
                bm25.append(sum(self.idf.get(w, 0) * counts[w] * 2.2 / (counts[w] + norm)
                                for w in words if counts[w]))
            ranks = np.maximum(ranks, bm25)
        lexical = ranks / max(1, ranks.max())
        scores = lexical.copy()
        if embed is not None and monotonic() >= self.dense_retry_at:
            try:
                self.warm(embed)
                query_vectors = embed(query)
                similarity = (query_vectors @ self.dense.T).max(axis=0)
                scores = .55 * lexical + .45 * np.maximum(0, similarity)
            except (ValueError, RuntimeError, OSError):
                pass
        # Rerank by product and adjacent contextual passages. We retain only
        # original public sections, plus narrowly matched approved guides.
        eligible = [i for i, p in enumerate(self.passages) if (scores[i] >= .08 or lexical[i] > 0)
                    and (not search_sections or p.section in search_sections)]
        if not eligible:
            return []
        ordered = sorted(eligible, key=lambda i: (scores[i] + .10 * (self.passages[i].section in sections)),
                         reverse=True)
        chosen = set(ordered[:(14 if expanded else 8)])
        if sections and not any(self.passages[i].section in sections for i in chosen):
            anchor = next((i for i in ordered if self.passages[i].section in sections), None)
            if anchor is not None:
                chosen.add(anchor)
        for i in tuple(chosen):
            for j in (i - 1, i + 1):
                if 0 <= j < len(self.passages) and self.passages[j].section == self.passages[i].section:
                    chosen.add(j)
        evidence = []
        for i in sorted(chosen, key=lambda i: scores[i], reverse=True):
            passage = self.passages[i]
            conditions = tuple(line for line in passage.text.splitlines()
                               if re.search(r"если|при |кроме|до |от |лимит|зависит|только|не ", line, re.I))
            evidence.append(Evidence(passage, version, effective,
                                     scope.category_title if scope else passage.section, conditions))
        return evidence[:24 if expanded else 14]


class EvidenceGate:
    @staticmethod
    def check(evidence, topic, *, as_of):
        if not evidence:
            return "Не найдены доказательства для интента"
        scope = TOPICS_BY_ID.get(topic)
        if scope is None or any(item.effective_from > as_of for item in evidence):
            return "Не подтверждена редакция на запрошенную дату"
        if not set(scope.sections).intersection(item.passage.section for item in evidence):
            return "Источники не относятся к продукту"
        rows = {}
        try:
            for item in evidence:
                original = source_text(item.passage.source)
                lines = original.splitlines()
                if not lines or not lines[0].startswith("|") or len(lines) < 3 or not re.match(r"\|\s*[-:]", lines[1]):
                    continue
                header = tuple(cell.strip() for cell in lines[0].strip("|").split("|"))
                for line in lines[2:]:
                    if not line.startswith("|"):
                        break
                    cells = tuple(cell.strip() for cell in line.strip("|").split("|"))
                    if len(cells) != len(header):
                        return "Повреждённая таблица условий"
                    # Scope rows to the same original document section and
                    # header, avoiding false conflicts between products.
                    key = (item.passage.section, header, cells[0])
                    if key in rows and rows[key] != cells[1:]:
                        return "Противоречащие строки тарифа"
                    rows[key] = cells[1:]
        except ValueError:
            return "Ссылка не разрешается в оригинальный документ"
        return None


@lru_cache(maxsize=1)
def hybrid_search():
    return HybridSearch()
