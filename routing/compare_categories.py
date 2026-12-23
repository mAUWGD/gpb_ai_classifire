"""Compare lexical category classifiers on the project's grouped folds."""

import re
from collections import Counter

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import f1_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import FeatureUnion
from sklearn.svm import LinearSVC
from threadpoolctl import threadpool_limits

try:
    from .clean import clean_text
    from .evaluate_dataset import DEFAULT_DATASET, load_labelled_rows
except ImportError:
    from clean import clean_text
    from evaluate_dataset import DEFAULT_DATASET, load_labelled_rows


def template_key(text):
    return re.sub(r"\d+", "0", clean_text(text).casefold())


def make_features(kind):
    word = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
    char = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)
    if kind == "word":
        return word
    if kind == "char":
        return char
    return FeatureUnion([("word", word), ("char", char)])


def main():
    rows = load_labelled_rows(DEFAULT_DATASET)
    texts = np.array([r["text"] for r in rows])
    labels = np.array([r["category"] for r in rows])
    normalized = [clean_text(t).casefold() for t in texts]
    templates = [template_key(t) for t in texts]
    with threadpool_limits(limits=1):
        for split, groups in (("text", normalized), ("template", templates)):
            folds = list(StratifiedGroupKFold(5, shuffle=True, random_state=42)
                         .split(texts, labels, groups=groups))
            for kind in ("word", "char", "both"):
                configs = [(c, weighting) for c in (0.2, 1, 5) for weighting in (False, True)]
                outputs = {config: np.empty_like(labels) for config in configs}
                for train, test in folds:
                    vectorizer = make_features(kind)
                    train_texts = [templates[i] for i in train]
                    x_train = vectorizer.fit_transform(train_texts)
                    x_test = vectorizer.transform([templates[i] for i in test])
                    counts = Counter(train_texts)
                    for c, weighting in configs:
                        weights = None if not weighting else [1 / counts[t] for t in train_texts]
                        model = LinearSVC(C=c, class_weight="balanced", random_state=42)
                        model.fit(x_train, labels[train], sample_weight=weights)
                        outputs[c, weighting][test] = model.predict(x_test)
                print(split, kind, {key: round(f1_score(labels, pred, average="macro"), 4)
                                    for key, pred in outputs.items()}, flush=True)


if __name__ == "__main__":
    main()
