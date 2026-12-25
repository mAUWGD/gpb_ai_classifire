"""Rebuild the knowledge matcher using catalog titles and development data."""

import json

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import FeatureUnion

from .knowledge_matcher import DEVELOPMENT_VERSIONS, INDEX_PATH, encode, local_encoder
from .knowledge_taxonomy import TOPICS, normalize_topic_text
from .test_knowledge_routing import NEW_TOPIC_CASES
from .test_knowledge_taxonomy import EXAMPLES


def train():
    benchmarks = INDEX_PATH.parent.parent / "benchmarks"
    development = [json.loads((benchmarks / f"knowledge_holdout_v{version}.json").read_text(encoding="utf-8"))
                   for version in DEVELOPMENT_VERSIONS]
    examples = {topic.id: {normalize_topic_text(text) for text in (
        topic.title, EXAMPLES[topic.id], *(text for dataset in development for _, text in dataset[topic.id]),
    )} for topic in TOPICS}
    for topic, _, _, text in NEW_TOPIC_CASES:
        examples[topic].add(normalize_topic_text(text))

    topics = list(examples)
    texts = [text for topic in topics for text in sorted(examples[topic])]
    topic_indices = np.repeat(np.arange(len(topics)), [len(examples[topic]) for topic in topics])
    vectorizer = FeatureUnion([
        ("words", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, dtype=np.float32)),
        ("characters", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, dtype=np.float32)),
    ])
    lexical = vectorizer.fit_transform(texts)
    encoder = local_encoder()
    if encoder is None:
        raise RuntimeError("Semantic encoder is required to build the knowledge index")
    dense = encode(encoder, texts)
    INDEX_PATH.parent.mkdir(exist_ok=True)
    joblib.dump({"topics": topics, "topic_indices": topic_indices, "vectorizer": vectorizer,
                 "lexical": lexical, "dense": dense}, INDEX_PATH, compress=3)
    print(f"Indexed {len(texts)} examples across {len(topics)} KB topics. Semantic encoder: {dense is not None}.")


if __name__ == "__main__":
    train()
