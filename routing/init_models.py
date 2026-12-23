"""Train the request classifiers from the labelled JSONL dataset."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

import joblib
from sklearn.dummy import DummyClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion
from threadpoolctl import threadpool_limits

try:
    from .category_rules import template_key
    from .operation_classifier import INTENT_FILENAME, train_operation_classifier
except ImportError:
    from category_rules import template_key
    from operation_classifier import INTENT_FILENAME, train_operation_classifier


MODULE_DIR = Path(__file__).resolve().parent
DEFAULT_DATASET = MODULE_DIR.parent / "bank_support_dataset.jsonl"
DEFAULT_MODELS_DIR = MODULE_DIR / "models"
TARGET_FIELDS = ("category", "complexity", "priority")


def load_labelled_rows(dataset_path: Path) -> list[dict[str, Any]]:
    """Read JSONL records with the fields needed by the MVP classifier."""
    rows = []
    with dataset_path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(
                    f"Invalid JSON on line {line_number} of {dataset_path}"
                ) from error

            text = row.get("text")
            if not isinstance(text, str) or not text.strip():
                continue
            if all(row.get(field) is not None for field in TARGET_FIELDS):
                rows.append(row)

    if not rows:
        raise ValueError(f"No labelled messages found in {dataset_path}")
    return rows


def make_model(labels: list[str], *, random_state: int = 42):
    """Create a classifier that works for both one-class and multi-class data."""
    class_count = len(set(labels))
    if class_count == 1:
        return DummyClassifier(strategy="constant", constant=labels[0])
    return LogisticRegression(
        class_weight="balanced",
        max_iter=1500,
        random_state=random_state,
    )


def train_models(
    dataset_path: Path = DEFAULT_DATASET,
    models_dir: Path = DEFAULT_MODELS_DIR,
) -> dict[str, int]:
    """Fit and save routing models; unlabelled sentiment/status are omitted."""
    rows = load_labelled_rows(Path(dataset_path))
    with threadpool_limits(limits=1):
        artifacts, label_counts = fit_routing_models(rows)
    artifacts[INTENT_FILENAME] = train_operation_classifier()

    models_dir = Path(models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)
    for filename, model in artifacts.items():
        joblib.dump(model, models_dir / filename)

    return label_counts


def fit_routing_models(rows: list[dict[str, Any]], *, baseline: bool = False):
    """Use the same fitting code for the released model and for each fold."""
    texts = [row["text"] for row in rows]
    word = TfidfVectorizer(
        lowercase=True,
        ngram_range=(1, 2),
        max_features=50_000,
        sublinear_tf=True,
    )
    if baseline:
        vectorizer = word
    else:
        texts = [template_key(text) for text in texts]
        chars = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)
        vectorizer = FeatureUnion([("word", word), ("char", chars)])
        vectorizer.normalize_numeric_templates = True
    features = vectorizer.fit_transform(texts)
    repetitions = Counter(texts)

    artifacts = {"vectorizer.pkl": vectorizer}
    label_counts: dict[str, int] = {"messages": len(rows)}

    for field in TARGET_FIELDS:
        labels = [row[field] for row in rows]
        model = make_model(labels)
        if field == "category" and not baseline:
            # Equalize numeric templates within each category. Preserve the
            # overall total weight so regularization stays on a similar scale.
            proportions = [1 / repetitions[text] for text in texts]
            scale = len(texts) / sum(proportions)
            model.fit(features, labels, sample_weight=[p * scale for p in proportions])
        else:
            model.fit(features, labels)
        artifacts[f"{field}_model.pkl"] = model
        label_counts[field] = len(set(labels))

    subcategory_models = {}
    for category in sorted({row["category"] for row in rows}):
        indexes = [
            index
            for index, row in enumerate(rows)
            if row["category"] == category and row.get("subcategory") is not None
        ]
        labels = [rows[index]["subcategory"] for index in indexes]
        if not labels:
            continue
        subcategory_models[category] = make_model(labels).fit(
            features[indexes], labels
        )
    artifacts["subcategory_models.pkl"] = subcategory_models
    label_counts["subcategory_models"] = len(subcategory_models)

    return artifacts, label_counts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Train message-routing models from the labelled JSONL data."
    )
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DEFAULT_DATASET,
        help="Path to bank_support_dataset.jsonl",
    )
    parser.add_argument(
        "--models-dir",
        type=Path,
        default=DEFAULT_MODELS_DIR,
        help="Directory where classifier model files are written",
    )
    args = parser.parse_args()

    counts = train_models(args.dataset, args.models_dir)
    print(
        f"Trained on {counts['messages']} labelled messages; "
        f"categories={counts['category']}, "
        f"complexities={counts['complexity']}, "
        f"priorities={counts['priority']}, "
        f"subcategory_models={counts['subcategory_models']}."
    )
    print("Sentiment and status models were skipped because the dataset has no labels for them.")


if __name__ == "__main__":
    main()
