"""Retrieve the closest knowledge base topic from labelled client phrasings."""

from __future__ import annotations

from functools import lru_cache
import os
import re
from pathlib import Path

import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression
from scipy.sparse import vstack
from threadpoolctl import threadpool_limits

try:
    from .semantic_examples import TOPIC_DESCRIPTIONS
except ImportError:
    from semantic_examples import TOPIC_DESCRIPTIONS


INDEX_PATH = Path(__file__).with_name("models") / "knowledge_matcher.joblib"
ENCODER_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
ENCODER_REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
DEVELOPMENT_VERSIONS = (1, 2, 3, 4, 5)


@lru_cache(maxsize=1)
def local_encoder():
    """Load the model used to build the semantic index, without downloading on a client request."""
    try:
        from huggingface_hub import try_to_load_from_cache

        manifest = try_to_load_from_cache(ENCODER_NAME, "modules.json", revision=ENCODER_REVISION)
        if not isinstance(manifest, str):
            return None
        from sentence_transformers import SentenceTransformer
        import torch

        torch.set_num_threads(int(os.getenv("OMP_NUM_THREADS", "2")))
        return SentenceTransformer(str(Path(manifest).parent), local_files_only=True, device="cpu")
    except (ImportError, OSError, RuntimeError):
        return None


@lru_cache(maxsize=1)
def load_index():
    if not INDEX_PATH.is_file():
        return None
    index = joblib.load(INDEX_PATH)
    encoder = local_encoder() if index["dense"] is not None else None
    if encoder is None:
        return index
    texts = [text.casefold().replace("ё", "е") for examples in TOPIC_DESCRIPTIONS.values() for text in examples]
    topics = list(index["topics"])
    if "other" not in topics:
        topics.append("other")
    labels = [topics.index(topic) for topic, examples in TOPIC_DESCRIPTIONS.items() for _ in examples]
    indices = np.concatenate((index["topic_indices"], labels))
    order = np.argsort(indices, kind="stable")
    return {**index, "topics": topics, "topic_indices": indices[order],
            "lexical": vstack((index["lexical"], index["vectorizer"].transform(texts)), format="csr")[order],
            "dense": np.concatenate((index["dense"], encode(encoder, texts)))[order]}


def encode(encoder, texts):
    return encoder.encode(texts, normalize_embeddings=True, show_progress_bar=False)


@lru_cache(maxsize=1)
def load_semantic_classifier():
    index = load_index()
    if index is None or index["dense"] is None:
        raise ValueError("Semantic knowledge index is unavailable")
    # Fit only the existing labelled development embeddings, never the evaluation dataset.
    with threadpool_limits(limits=2):
        return LogisticRegression(C=30, max_iter=500, class_weight="balanced").fit(
            index["dense"], index["topic_indices"],
        )


@lru_cache(maxsize=4096)
def match_topic(text: str) -> tuple[str, float, float] | None:
    """Return the best eligible topic, its score, and its lead over the runner-up."""
    return match_topics([text])[0]


def match_topics(texts: list[str]) -> list[tuple[str, float, float] | None]:
    """Batch inference using the same semantic classifier as individual requests."""
    if not texts:
        return []
    index = load_index()
    if index is None or index["dense"] is None:
        raise ValueError("Semantic knowledge index is unavailable")

    vectorizer = index["vectorizer"]
    # FeatureUnion concatenates separately normalized word and character vectors.
    lexical = (index["lexical"] @ vectorizer.transform(texts).T).toarray().T / 2
    dense = index["dense"]
    encoder = local_encoder()
    if encoder is None:
        raise ValueError("Semantic encoder is unavailable")
    embedding = encode(encoder, texts)
    semantic = embedding @ dense.T
    scores = 0.76 * semantic + 0.24 * lexical

    # A second independently worded example dampens matches driven by one stray phrase.
    groups = np.split(scores, np.flatnonzero(np.diff(index["topic_indices"])) + 1, axis=1)
    by_topic = np.stack([group.max(axis=1) * 0.85 + np.sort(group, axis=1)[:, -2] * 0.15 for group in groups], axis=1)
    similarity = np.exp(12 * (by_topic - by_topic.max(axis=1, keepdims=True)))
    similarity /= similarity.sum(axis=1, keepdims=True)
    probabilities = load_semantic_classifier().predict_proba(embedding)
    ranking = 0.75 * similarity + 0.25 * probabilities
    # Disambiguate only neighbouring candidates with explicit evidence for
    # the requested action. Keep the semantic floor and risk checks intact.
    results = []
    for row, (second, best) in enumerate(np.argsort(ranking, axis=1)[:, -2:]):
        winner = index["topics"][best]
        margin = ranking[row, best] - ranking[row, second]
        for alternatives, target, pattern in _AMBIGUITIES:
            if winner in alternatives and pattern.search(texts[row]):
                candidate = index["topics"].index(target)
                if by_topic[row, candidate] >= 0.38:
                    # The target has no model lead. Don't manufacture confidence.
                    best, margin = candidate, 0.0
                break
        topic = index["topics"][best]
        score = by_topic[row, best]
        results.append(None if score < 0.38 or topic == "other" else (topic, float(score), float(margin)))
    return results


_AMBIGUITIES = (
    ({"deposit_early_termination"}, "deposit_topup_withdrawal",
     re.compile(r"(?:снять|снимать|забрать|вывести) часть (?:сумм|денег|вклад|средств)|частичн\w+ сняти")),
    ({"deposit_topup_withdrawal", "deposit_interest_payout", "deposit_income_calculator"},
     "deposit_rates", re.compile(r"\bставк[аиуе]\s+(?:сейчас\s+)?по\s+(?:вклад|депозит)")),
    ({"missing_card_in_app"}, "card_blocking",
     re.compile(r"карт\w*.{0,30}перестал\w* (?:проходить|работать)|отказ банка")),
    ({"card_blocking"}, "card_unblocking", re.compile(r"\bразблокир|снять блокировк|\b(?:unblock|unlock)\b")),
)
