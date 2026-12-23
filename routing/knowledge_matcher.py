"""Retrieve the closest knowledge base topic from labelled client phrasings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np


INDEX_PATH = Path(__file__).with_name("models") / "knowledge_matcher.joblib"
ENCODER_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
DEVELOPMENT_VERSIONS = (1, 2, 3, 4, 5)


@lru_cache(maxsize=1)
def local_encoder():
    """Use the encoder if cached locally. The lexical index also works offline."""
    try:
        from huggingface_hub import try_to_load_from_cache

        manifest = try_to_load_from_cache(ENCODER_NAME, "modules.json")
        if not isinstance(manifest, str):
            return None
        from sentence_transformers import SentenceTransformer

        return SentenceTransformer(str(Path(manifest).parent), local_files_only=True, device="cpu")
    except (ImportError, OSError, RuntimeError):
        return None


@lru_cache(maxsize=1)
def load_index():
    return joblib.load(INDEX_PATH) if INDEX_PATH.is_file() else None


def encode(encoder, texts):
    return encoder.encode(texts, normalize_embeddings=True, show_progress_bar=False)


@lru_cache(maxsize=4096)
def match_topic(text: str) -> tuple[str, float, float] | None:
    """Return the best eligible topic, its score, and its lead over the runner-up."""
    index = load_index()
    if index is None:
        return None

    vectorizer = index["vectorizer"]
    # FeatureUnion concatenates separately normalized word and character vectors.
    lexical = (index["lexical"] @ vectorizer.transform([text]).T).toarray().ravel() / 2
    dense = index["dense"]
    encoder = local_encoder() if dense is not None else None
    if encoder is None:
        scores = lexical
        min_score = 0.15
    else:
        semantic = dense @ encode(encoder, [text])[0]
        scores = 0.76 * semantic + 0.24 * lexical
        min_score = 0.42

    # A second independently worded example dampens matches driven by one stray phrase.
    groups = np.split(scores, np.flatnonzero(np.diff(index["topic_indices"])) + 1)
    by_topic = np.array([group.max() * 0.85 + np.sort(group)[-2] * 0.15 for group in groups])
    best, second = np.argsort(by_topic)[-1:-3:-1]
    score = by_topic[best]
    margin = score - by_topic[second]
    if score < min_score or margin < 0.012:
        return None
    return index["topics"][best], float(score), float(margin)
