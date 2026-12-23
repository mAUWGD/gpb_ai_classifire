"""Evaluate message classification and routing with stratified OOF folds."""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from time import perf_counter
from typing import Any

import numpy as np
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import StratifiedGroupKFold
from threadpoolctl import threadpool_limits

try:
    from .category_rules import template_key
    from .init_models import DEFAULT_DATASET, fit_routing_models
    from .clean import clean_text
    from .main import process_message
    from .classifier import MessageClassifier
    from .operation_classifier import train_operation_classifier
except ImportError:  # pragma: no cover - direct script execution
    from category_rules import template_key
    from init_models import DEFAULT_DATASET, fit_routing_models
    from clean import clean_text
    from main import process_message
    from classifier import MessageClassifier
    from operation_classifier import train_operation_classifier


MODULE_DIR = Path(__file__).resolve().parent
REPORT_DIR = MODULE_DIR / "reports"
REPORT_PATH = REPORT_DIR / "dataset_evaluation.md"
PREDICTIONS_PATH = REPORT_DIR / "out_of_fold_predictions.csv"
FOLD_COUNT = 5
RANDOM_STATE = 42
DATASET_FIRST_QUEUE = {"auto": "L1", "l2": "L2", "escalated": "HITL"}
FIRST_QUEUES = ("L1", "L2", "HITL")


def load_labelled_rows(dataset_path: Path) -> list[dict[str, Any]]:
    rows = []
    with dataset_path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid JSON on line {line_number}") from error
            required = (
                "text",
                "category",
                "subcategory",
                "complexity",
                "priority",
                "resolution_type",
            )
            if all(row.get(field) is not None for field in required):
                rows.append(row)
    if not rows:
        raise ValueError(f"No fully labelled rows found in {dataset_path}")
    return rows


def make_folds(labels, groups, *, split, seed):
    """Keep each group intact and spread rare templates across different folds."""
    if split == "text":
        return StratifiedGroupKFold(FOLD_COUNT, shuffle=True, random_state=seed).split(
            np.zeros(len(labels)), labels, groups=groups
        )

    indexes_by_group = defaultdict(list)
    for index, key in enumerate(groups):
        indexes_by_group[key].append(index)

    groups_by_label = defaultdict(list)
    for indexes in indexes_by_group.values():
        label = Counter(labels[i] for i in indexes).most_common(1)[0][0]
        groups_by_label[label].append(indexes)

    rng = np.random.default_rng(seed)
    test_folds = [[] for _ in range(FOLD_COUNT)]
    for label in sorted(groups_by_label):
        label_groups = groups_by_label[label]
        if len(label_groups) < 2:
            raise ValueError(f"Category {label} needs at least two template groups")
        rng.shuffle(label_groups)
        label_groups.sort(key=len, reverse=True)
        fold_order = list(rng.permutation(FOLD_COUNT))
        for start in range(0, len(label_groups), FOLD_COUNT):
            fold_order.sort(key=lambda fold: len(test_folds[fold]))
            batch = label_groups[start:start + FOLD_COUNT]
            for fold, indexes in zip(fold_order, batch):
                test_folds[fold].extend(indexes)

    all_indexes = np.arange(len(labels))
    return [(np.setdiff1d(all_indexes, test), sorted(test)) for test in test_folds]


def is_critical_case(row: dict[str, Any]) -> bool:
    category = row.get("category", row.get("true_category"))
    subcategory = row.get("subcategory", row.get("true_subcategory"))
    priority = row.get("priority", row.get("true_priority"))
    complexity = row.get("complexity", row.get("true_complexity"))
    return (
        category in {"complaint", "fraud_security"}
        or subcategory
        in {"fraud_report", "social_engineering", "toxic", "prompt_injection"}
        or priority == "critical"
        or complexity == "escalation"
    )


def macro_f1(rows: list[dict[str, Any]], field: str) -> float:
    return float(
        f1_score(
            [row[f"true_{field}"] for row in rows],
            [row[f"predicted_{field}"] for row in rows],
            average="macro",
            zero_division=0,
        )
    )


def pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def evaluate(dataset_path: Path = DEFAULT_DATASET, *, split="template",
             variant="hybrid", seed=RANDOM_STATE) -> dict[str, Any]:
    rows = load_labelled_rows(Path(dataset_path))
    operation_classifier = train_operation_classifier()
    evaluation_rows = []
    category_labels = sorted({row["category"] for row in rows})
    text_groups = [clean_text(row["text"]).casefold() for row in rows]
    groups = text_groups if split == "text" else [template_key(row["text"]) for row in rows]
    category_truth = []
    category_predictions = []
    latencies_ms = []

    for fold_number, (train_indexes, test_indexes) in enumerate(
        make_folds(
            [row["category"] for row in rows],
            groups, split=split, seed=seed,
        ),
        start=1,
    ):
        train_rows = [rows[index] for index in train_indexes]
        if {groups[i] for i in train_indexes} & {groups[i] for i in test_indexes}:
            raise ValueError("A text group is present in both training and test")
        with threadpool_limits(limits=1):
            artifacts, _ = fit_routing_models(train_rows, baseline=variant == "baseline")
        classifier = MessageClassifier.from_artifacts(
            artifacts, use_category_rules=variant == "hybrid"
        )

        for index in test_indexes:
            source = rows[index]
            predicted = classifier.predict(source["text"])
            category_truth.append(source["category"])
            category_predictions.append(predicted["routing_category"])

            start = perf_counter()
            routed = process_message(
                {
                    "request_id": source.get("request_id"),
                    "channel": source.get("channel"),
                    "client_id": source.get("client_id"),
                    "client_segment": source.get("client_segment"),
                    "text": source["text"],
                },
                operation_classifier=operation_classifier,
            )
            elapsed_ms = (perf_counter() - start) * 1000
            latencies_ms.append(elapsed_ms)

            evaluation_rows.append(
                {
                    "request_id": source.get("request_id"),
                    "fold": fold_number,
                    "true_category": source["category"],
                    "predicted_category": predicted["routing_category"],
                    "category_source": predicted["routing_category_source"],
                    "knowledge_category": predicted["category"],
                    "knowledge_subcategory": predicted["subcategory"],
                    "true_subcategory": source["subcategory"],
                    "predicted_subcategory": predicted["routing_subcategory"],
                    "true_complexity": source["complexity"],
                    "predicted_complexity": predicted["complexity"],
                    "true_priority": source["priority"],
                    "critical_case": is_critical_case(source),
                    "predicted_priority": predicted["priority"],
                    "confidence": predicted["confidence"],
                    "true_resolution_type": source["resolution_type"],
                    "true_first_queue": DATASET_FIRST_QUEUE[source["resolution_type"]],
                    "predicted_first_queue": routed["first_queue"],
                    "predicted_resolution_type": routed["resolution_type"],
                    "routing_branch": routed["branch"],
                    "routing_reason": routed["reason"],
                    "requires_human_confirmation": routed["requires_human_confirmation"],
                    "requires_hitl_review": routed["requires_hitl_review"],
                    "work_items": json.dumps(routed["work_items"], ensure_ascii=False),
                    "operation_intent": (routed["classification"] or {}).get("operation_intent"),
                    "operation_intent_score": (routed["classification"] or {}).get("operation_intent_score"),
                    "clarification_question": routed["clarification_question"],
                    "latency_ms": elapsed_ms,
                }
            )

        print(
            f"Fold {fold_number}/{FOLD_COUNT} complete: "
            f"train={len(train_indexes)}, test={len(test_indexes)}"
        )

    n = len(evaluation_rows)
    true_resolution = [row["true_resolution_type"] for row in evaluation_rows]
    predicted_resolution = [
        row["predicted_resolution_type"] for row in evaluation_rows
    ]
    expected_queues = [row["true_first_queue"] for row in evaluation_rows]
    predicted_queues = [row["predicted_first_queue"] for row in evaluation_rows]
    queue_f1 = f1_score(expected_queues, predicted_queues, labels=FIRST_QUEUES,
                        average=None, zero_division=0)
    true_escalated = [value == "escalated" for value in true_resolution]
    predicted_escalated = [value == "escalated" for value in predicted_resolution]
    hitl_review = [row["requires_hitl_review"] for row in evaluation_rows]
    correct_escalations = sum(
        actual and predicted for actual, predicted in zip(true_escalated, predicted_escalated)
    )

    critical_rows = [row for row in evaluation_rows if is_critical_case(row)]
    missed_critical_ids = [row["request_id"] for row in critical_rows
                           if row["predicted_resolution_type"] != "escalated"]
    missed_critical_review_ids = [row["request_id"] for row in critical_rows
                                  if not row["requires_hitl_review"]]
    hitl_review_matches = sum(actual and review for actual, review in zip(true_escalated, hitl_review))
    critical_expected_escalations = [
        row for row in critical_rows if row["true_resolution_type"] == "escalated"
    ]
    critical_recall = (
        sum(row["predicted_resolution_type"] == "escalated"
            for row in critical_expected_escalations)
        / len(critical_expected_escalations)
        if critical_expected_escalations
        else math.nan
    )

    auto_count = sum(value == "auto" for value in predicted_resolution)
    false_auto_count = sum(
        predicted == "auto" and truth != "auto"
        for truth, predicted in zip(true_resolution, predicted_resolution)
    )
    critical_all_recall = (
        sum(row["predicted_resolution_type"] == "escalated" for row in critical_rows)
        / len(critical_rows)
        if critical_rows
        else math.nan
    )

    metrics = {
        "sample_count": n,
        "variant": variant,
        "split": split,
        "seed": seed,
        "fold_group_count": len(set(groups)),
        "unique_text_groups": len(set(text_groups)),
        "duplicate_text_rows": n - len(set(text_groups)),
        "knowledge_match_count": sum(row["knowledge_subcategory"] is not None for row in evaluation_rows),
        "knowledge_topics_seen": len({row["knowledge_subcategory"] for row in evaluation_rows
                                      if row["knowledge_subcategory"] is not None}),
        "category_macro_f1": float(
            f1_score(category_truth, category_predictions,
                     labels=category_labels, average="macro", zero_division=0)
        ),
        "category_accuracy": float(accuracy_score(category_truth, category_predictions)),
        "first_queue_macro_f1": float(np.mean(queue_f1)),
        "first_queue_f1": dict(zip(FIRST_QUEUES, map(float, queue_f1))),
        "first_queue_matrix": Counter(zip(expected_queues, predicted_queues)),
        "subcategory_macro_f1": macro_f1(evaluation_rows, "subcategory"),
        "complexity_macro_f1": macro_f1(evaluation_rows, "complexity"),
        "priority_macro_f1": macro_f1(evaluation_rows, "priority"),
        "resolution_macro_f1": float(
            f1_score(true_resolution, predicted_resolution,
                     labels=["auto", "l2", "escalated"],
                     average="macro", zero_division=0)
        ),
        "resolution_accuracy": float(accuracy_score(true_resolution, predicted_resolution)),
        "resolution_counts": dict(Counter(predicted_resolution)),
        "resolution_matrix": Counter(zip(true_resolution, predicted_resolution)),
        "routing_reasons": dict(Counter(row["routing_reason"] for row in evaluation_rows).most_common()),
        "extra_escalations": sum(predicted_escalated) - correct_escalations,
        "missed_escalations": sum(true_escalated) - correct_escalations,
        "escalation_precision": (
            correct_escalations / sum(predicted_escalated) if any(predicted_escalated) else math.nan
        ),
        "hitl_review_count": sum(hitl_review),
        "deferred_hitl_count": sum(review and not direct for review, direct in zip(hitl_review, predicted_escalated)),
        "hitl_review_precision_against_primary_labels": (
            hitl_review_matches / sum(hitl_review) if any(hitl_review) else math.nan
        ),
        "category_rule_overrides": sum(row["category_source"] == "rule" for row in evaluation_rows),
        "escalation_recall": float(
            sum(actual and predicted for actual, predicted
                in zip(true_escalated, predicted_escalated))
            / sum(true_escalated)
        ) if any(true_escalated) else math.nan,
        "critical_expected_escalation_count": len(critical_expected_escalations),
        "critical_escalation_recall": critical_recall,
        "critical_case_count": len(critical_rows),
        "missed_critical_ids": missed_critical_ids,
        "missed_critical_review_ids": missed_critical_review_ids,
        "critical_case_escalation_rate": critical_all_recall,
        "auto_count": auto_count,
        "containment": auto_count / n if n else math.nan,
        "false_auto_count": false_auto_count,
        "false_resolve_rate": false_auto_count / auto_count if auto_count else math.nan,
        "latency_p50_ms": float(np.percentile(latencies_ms, 50)),
        "latency_p95_ms": float(np.percentile(latencies_ms, 95)),
        "category_labels": category_labels,
        "category_f1": {
            label: float(score)
            for label, score in zip(
                category_labels,
                f1_score(category_truth, category_predictions,
                         labels=category_labels, average=None, zero_division=0),
            )
        },
    }

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    suffix = "" if (split, variant, seed) == ("template", "hybrid", RANDOM_STATE) else f"_{split}_{variant}_{seed}"
    predictions_path = PREDICTIONS_PATH.with_stem(PREDICTIONS_PATH.stem + suffix)
    report_path = REPORT_PATH.with_stem(REPORT_PATH.stem + suffix)
    with predictions_path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(evaluation_rows[0]))
        writer.writeheader()
        writer.writerows(evaluation_rows)

    report = render_report(metrics, dataset_path, predictions_path.name)
    report_path.write_text(report, encoding="utf-8")
    print(f"Report: {report_path}\nPredictions: {predictions_path}")
    return metrics


def render_report(metrics: dict[str, Any], dataset_path: Path, predictions_name: str) -> str:
    critical_recall = (
        pct(metrics["critical_escalation_recall"])
        if math.isfinite(metrics["critical_escalation_recall"])
        else "N/A"
    )
    all_critical_rate = (
        pct(metrics["critical_case_escalation_rate"])
        if math.isfinite(metrics["critical_case_escalation_rate"])
        else "N/A"
    )
    escalation_recall = (
        pct(metrics["escalation_recall"])
        if math.isfinite(metrics["escalation_recall"])
        else "N/A"
    )
    false_resolve = (
        pct(metrics["false_resolve_rate"])
        if math.isfinite(metrics["false_resolve_rate"])
        else "N/A — no auto-resolved requests"
    )
    category_table = "\n".join(
        f"| `{label}` | {pct(score)} |"
        for label, score in metrics["category_f1"].items()
    )
    resolution_labels = ("auto", "l2", "escalated")
    resolution_table = "\n".join(
        f"| `{label}` | " + " | ".join(
            str(metrics["resolution_matrix"][label, prediction])
            for prediction in resolution_labels
        ) + " |"
        for label in resolution_labels
    )
    queue_table = "\n".join(
        f"| {label} | " + " | ".join(
            str(metrics["first_queue_matrix"][label, prediction]) for prediction in FIRST_QUEUES
        ) + f" | {pct(metrics['first_queue_f1'][label])} |"
        for label in FIRST_QUEUES
    )

    return f"""# Dataset evaluation

## Setup

- Dataset: `{dataset_path}`
- Labelled records evaluated: {metrics['sample_count']}
- Method: {FOLD_COUNT}-fold out-of-fold evaluation, split `{metrics['split']}` with {metrics['fold_group_count']} groups. The `template` split additionally groups texts differing only in numbers and distributes rare groups by category. The vectorizer and models are refit inside each fold.
- Unique normalized texts: {metrics['unique_text_groups']} of {metrics['sample_count']} labelled rows ({metrics['duplicate_text_rows']} repeated rows).
- Model: `{metrics['variant']}`. Rule overrides: {metrics['category_rule_overrides']}.
- Queue decisions use knowledge-base topics and independent risk/operation intent checks. The legacy classifiers are refit and scored only for comparison with the original category labels; their outputs do not enter queue decisions. The CSV includes the resolved knowledge-base categories and subcategories separately.
- Knowledge-base matching returned a topic for {metrics['knowledge_match_count']}/{metrics['sample_count']} rows across {metrics['knowledge_topics_seen']} topics. This is coverage of matching, not accuracy against the new taxonomy.
- Random seed: {metrics['seed']}
- A supervised operation-intent classifier learns from synthetic, paired examples outside the case dataset. It scores whole messages and clauses. Execution requests require HITL. When a separately useful read-only investigation is identified, the first route is L2 and the HITL decision waits for that step. Urgent, safety, and uncertain cases can still go directly to HITL.
- The case dataset has no explicit L1 label. For first-queue scoring, `auto` is the proxy for routine L1 cases, `l2` means L2, and `escalated` means HITL. L1 tasks are read-only intake or guidance; queue assignment does not count as closing the request. Planned HITL review is reported separately. The handler returns task plans for an operator dispatcher; it does not execute financial operations or deliver the plan to a ticketing service.
- For a generic failure with no named product or service, the handler can draft a clarification question for L2. Safety and mandatory human escalation are checked first.
- Policy sources: specification sections 3, 4 and 6 and the project knowledge base. They give no universal transaction amount threshold for HITL. A number in the message alone cannot trigger HITL, and product limits retain their documented scope. `vip` and `private` require human confirmation. Routine requests can go to L2 with that flag, while a separate risk or uncertainty trigger sends the request to HITL. `premium` has no documented equivalence to VIP.
- Since a grounded RAG answerer is not connected, containment is expected to be zero even when first-queue routing selects L1.

## Metrics required by the specification

| Metric | Result | TЗ target | Notes |
|---|---:|---:|---|
| Category macro-F1 | {pct(metrics['category_macro_f1'])} | ≥95% | Out-of-fold classifier predictions |
| First-queue macro-F1 (L1, L2, HITL) | {pct(metrics['first_queue_macro_f1'])} | >95% | Dataset label mapping described above |
| Containment | {pct(metrics['containment'])} | 30–40% | {metrics['auto_count']} auto-resolved of {metrics['sample_count']}; RAG is not connected |
| False-resolve | {false_resolve} | <2% | Undefined when there are no auto-resolved requests; false auto count is {metrics['false_auto_count']} |
| Escalation recall on critical labelled cases | {critical_recall} | All critical cases escalated | Among critical cases whose dataset resolution label is `escalated` ({metrics['critical_expected_escalation_count']} cases) |
| Escalation recall on all labelled escalations | {escalation_recall} | — | Among all rows labelled `escalated` |
| Immediate HITL rate across the full critical group | {all_critical_rate} | — | {metrics['critical_case_count'] - len(metrics['missed_critical_ids'])}/{metrics['critical_case_count']} start directly at HITL |
| Critical requests missing any HITL review | {len(metrics['missed_critical_review_ids'])} | 0 | Counts both immediate and gated HITL review |
| Inference latency p50 | {metrics['latency_p50_ms']:.2f} ms | Report p50/p95 | Handler only; excludes fold training |
| Inference latency p95 | {metrics['latency_p95_ms']:.2f} ms | Report p50/p95 | Handler only; excludes fold training |
| First-response time (FRT) | Not measured | <1 min auto reply; <5 min routed median | Channel reply and operator queue integrations are not connected |
| Cost per request | $0 external API cost | Report cost | No paid LLM/API call is used; CPU/hosting cost is not priced here |

## Additional classification metrics

### First-queue confusion matrix and F1

| Expected queue | Predicted L1 | Predicted L2 | Predicted HITL | F1 |
|---|---:|---:|---:|---:|
{queue_table}

| Field | Macro-F1 |
|---|---:|
| Subcategory | {pct(metrics['subcategory_macro_f1'])} |
| Complexity | {pct(metrics['complexity_macro_f1'])} |
| Priority | {pct(metrics['priority_macro_f1'])} |
| Resolution type | {pct(metrics['resolution_macro_f1'])} |
| Resolution accuracy | {pct(metrics['resolution_accuracy'])} |
| First-queue HITL precision | {pct(metrics['escalation_precision'])} |
| Category accuracy | {pct(metrics['category_accuracy'])} |

Resolution counts: `{metrics['resolution_counts']}`.

Against dataset labels, {metrics['extra_escalations']} additional direct escalations and {metrics['missed_escalations']} missed direct escalations. Requests with an independent safety or urgent risk can still go directly to HITL even if labelled `l2`.

HITL review is present for {metrics['hitl_review_count']} requests. For {metrics['deferred_hitl_count']} of them L2 is first. If every planned review is compared with the dataset's first-queue labels, the precision is {pct(metrics['hitl_review_precision_against_primary_labels'])}.

Critical requests without a HITL review: {len(metrics['missed_critical_review_ids'])}. Request IDs: `{metrics['missed_critical_review_ids']}`. Critical requests with a first queue other than HITL: {len(metrics['missed_critical_ids'])}.

Routing reasons: `{metrics['routing_reasons']}`.

| Dataset label | Predicted auto | Predicted L2 | Predicted escalated |
|---|---:|---:|---:|
{resolution_table}

### Per-category F1

| Category | F1 |
|---|---:|
{category_table}

## Interpretation and limitations

- The evaluation uses only labelled rows from the project dataset. Unlabelled rows are excluded from supervised metrics.
- Domain rules were developed after reviewing errors on this benchmark, so the hybrid score is a development metric. An independent set with new wording is needed to estimate performance on incoming traffic.
- The critical-case set is defined as complaint or fraud/security category, fraud/social-engineering/toxic/prompt-injection subcategory, critical priority, or escalation complexity.
- The false-resolve rate is N/A because the current handler has no grounded RAG answerer and therefore emits no autonomous answers. This does not establish that false-resolve is below the specification's 2% target.
- The PII checks are heuristic; toxicity and P11 detectors are not configured by default. Treat the safety recall results as limited to the currently implemented checks and routing rules.
- No Hugging Face data was added. The project dataset remains the benchmark target; external data would change the domain and would not replace this evaluation.

Out-of-fold row-level predictions are saved in `{predictions_name}`.
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--split", choices=("text", "template"), default="template")
    parser.add_argument("--variant", choices=("baseline", "lexical", "hybrid"), default="hybrid")
    parser.add_argument("--seed", type=int, default=RANDOM_STATE)
    args = parser.parse_args()
    results = evaluate(args.dataset, split=args.split, variant=args.variant, seed=args.seed)
    print(f"First-queue macro-F1: {pct(results['first_queue_macro_f1'])}")
    print(f"Category macro-F1: {pct(results['category_macro_f1'])}")
    print(f"Containment: {pct(results['containment'])}")
    print(f"Critical escalation recall: {pct(results['critical_escalation_recall'])}")
    print(f"Latency p50/p95: {results['latency_p50_ms']:.2f}/{results['latency_p95_ms']:.2f} ms")
