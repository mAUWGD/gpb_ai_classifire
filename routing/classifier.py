"""Model-backed classifier for the bank support request taxonomy."""

from __future__ import annotations

import math
from pathlib import Path

import joblib

try:
    from .category_rules import rule_category, template_key
    from .knowledge_taxonomy import classify_knowledge
except ImportError:
    from category_rules import rule_category, template_key
    from knowledge_taxonomy import classify_knowledge


class MessageClassifier:
    """Load the trained models and return predictions with confidence data."""

    def __init__(self, models_path: str | Path = "models") -> None:
        model_dir = Path(models_path)
        if not model_dir.is_absolute():
            model_dir = Path(__file__).resolve().parent / model_dir

        self.vectorizer = self._load_model(model_dir, "vectorizer.pkl")
        self.category_model = self._load_model(model_dir, "category_model.pkl")
        self.subcategory_models = self._load_model(
            model_dir, "subcategory_models.pkl"
        )
        self.complexity_model = self._load_model(model_dir, "complexity_model.pkl")
        self.priority_model = self._load_model(model_dir, "priority_model.pkl")
        self.sentiment_model = self._load_optional_model(
            model_dir, "sentiment_model.pkl"
        )
        self.status_model = self._load_optional_model(model_dir, "status_model.pkl")
        self.use_category_rules = True

    @classmethod
    def from_artifacts(cls, artifacts: dict, *, use_category_rules: bool = True):
        """Load in-memory artifacts using the same prediction path as runtime."""
        classifier = cls.__new__(cls)
        for name in ("vectorizer", "category_model", "subcategory_models",
                     "complexity_model", "priority_model"):
            setattr(classifier, name, artifacts[f"{name}.pkl"])
        classifier.sentiment_model = artifacts.get("sentiment_model.pkl")
        classifier.status_model = artifacts.get("status_model.pkl")
        classifier.use_category_rules = use_category_rules
        return classifier

    @staticmethod
    def _load_model(model_dir: Path, filename: str):
        model_path = model_dir / filename
        if not model_path.is_file():
            raise FileNotFoundError(f"Model file is missing: {model_path}")
        return joblib.load(model_path)

    @classmethod
    def _load_optional_model(cls, model_dir: Path, filename: str):
        model_path = model_dir / filename
        return cls._load_model(model_dir, filename) if model_path.is_file() else None

    @staticmethod
    def _predict_with_confidence(model, features) -> tuple[object, float | None]:
        label = model.predict(features)[0]
        if not hasattr(model, "predict_proba"):
            return label, None

        probabilities = model.predict_proba(features)[0]
        label_index = list(model.classes_).index(label)
        confidence = float(probabilities[label_index])
        if not math.isfinite(confidence) or not 0 <= confidence <= 1:
            return label, None
        return label, confidence

    def _predict(self, model, text: str):
        features = self._features(text)
        return model.predict(features)[0]

    def _features(self, text: str):
        if getattr(self.vectorizer, "normalize_numeric_templates", False):
            text = template_key(text)
        return self.vectorizer.transform([text])

    def _category(self, text: str, features):
        label, confidence = self._predict_with_confidence(self.category_model, features)
        if self.use_category_rules:
            rule_label = rule_category(text)
            if rule_label in self.subcategory_models and rule_label != label:
                # A rule has no calibrated probability. Never inherit the ML
                # probability of the discarded label for an automated route.
                return rule_label, None, "rule"
        return label, confidence, "model"

    def predict_category(self, text: str):
        """Return the client category documented in the knowledge base."""
        knowledge = classify_knowledge(text)
        return knowledge["category"] if knowledge else None

    def predict_subcategory(self, text: str, category: str | None = None):
        """Return the documented topic, optionally restricted to a category."""
        knowledge = classify_knowledge(text)
        if knowledge and (category is None or knowledge["category"] == category):
            return knowledge["subcategory"]
        return None

    def predict_complexity(self, text: str):
        """Predict request complexity."""
        return self._predict(self.complexity_model, text)

    def predict_priority(self, text: str):
        """Predict request priority."""
        return self._predict(self.priority_model, text)

    def predict_sentiment(self, text: str):
        """Predict message sentiment."""
        return self._predict(self.sentiment_model, text)

    def predict(self, text: str) -> dict:
        """Return the documented topic and independent routing-model labels.

        Confidence scores describe the four learned routing fields. The
        knowledge base match supplies source references, not a probability.
        """
        knowledge = classify_knowledge(text)
        features = self._features(text)
        category, category_confidence, category_source = self._category(text, features)

        subcategory_model = self.subcategory_models.get(category)
        if subcategory_model is None:
            raise ValueError(f"No subcategory model for category: {category}")
        subcategory, subcategory_confidence = self._predict_with_confidence(
            subcategory_model, features
        )

        complexity, complexity_confidence = self._predict_with_confidence(
            self.complexity_model, features
        )
        priority, priority_confidence = self._predict_with_confidence(
            self.priority_model, features
        )
        if self.sentiment_model is None:
            sentiment, sentiment_confidence = None, None
        else:
            sentiment, sentiment_confidence = self._predict_with_confidence(
                self.sentiment_model, features
            )

        confidence_by_field = {
            "category": category_confidence,
            "subcategory": subcategory_confidence,
            "complexity": complexity_confidence,
            "priority": priority_confidence,
            "sentiment": sentiment_confidence,
        }
        routing_confidences = [
            category_confidence,
            subcategory_confidence,
            complexity_confidence,
            priority_confidence,
        ]
        aggregate_confidence = (
            min(routing_confidences)
            if all(value is not None for value in routing_confidences)
            else None
        )

        return {
            "category": knowledge["category"] if knowledge else None,
            "subcategory": knowledge["subcategory"] if knowledge else None,
            "category_source": "knowledge_base" if knowledge else "unresolved",
            "knowledge_topic": knowledge,
            "routing_category": category,
            "routing_subcategory": subcategory,
            "routing_category_source": category_source,
            "complexity": complexity,
            "priority": priority,
            "sentiment": sentiment,
            "confidence": aggregate_confidence,
            "confidence_by_field": confidence_by_field,
        }

    def predict_status(self, text: str):
        """Keep the existing status-model API for callers that use it."""
        if self.status_model is None:
            raise FileNotFoundError("Model file is missing: status_model.pkl")
        return self._predict(self.status_model, text)
