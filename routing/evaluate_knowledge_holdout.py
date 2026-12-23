"""Evaluate a separately annotated benchmark covering the full KB taxonomy."""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from sklearn.metrics import accuracy_score, confusion_matrix, precision_recall_fscore_support

from .category_rules import template_key
from .init_models import DEFAULT_DATASET
from .intent_training import training_examples
from .knowledge_matcher import DEVELOPMENT_VERSIONS
from .knowledge_taxonomy import TOPICS_BY_ID
from .main import process_message
from .test_knowledge_routing import NEW_TOPIC_CASES
from .test_knowledge_taxonomy import EXAMPLES


MODULE_DIR = Path(__file__).resolve().parent
DATASET = MODULE_DIR / "benchmarks" / "knowledge_holdout_v1.json"
DEVELOPMENT_DATASETS = tuple(DATASET.with_name(f"knowledge_holdout_v{version}.json") for version in DEVELOPMENT_VERSIONS)
REPORT_DIR = MODULE_DIR / "reports"
QUEUES = ("L1", "L2", "HITL")
UNRESOLVED = "__unresolved__"


def load_cases(dataset: Path = DATASET) -> list[dict]:
    with dataset.open(encoding="utf-8") as stream:
        topics = json.load(stream)
    if topics.keys() != TOPICS_BY_ID.keys():
        raise ValueError(f"Benchmark taxonomy mismatch: {topics.keys() ^ TOPICS_BY_ID.keys()}")

    cases = []
    seen = set()
    for topic, examples in topics.items():
        if len(examples) < 2:
            raise ValueError(f"Expected more than one example for {topic}")
        for index, (decision, text) in enumerate(examples, start=1):
            if decision not in {*QUEUES, "L2+HITL"}:
                raise ValueError(f"Invalid annotation for {topic}: {decision}")
            key = template_key(text).rstrip(".!?")
            if not key or key in seen:
                raise ValueError(f"Empty or duplicate text for {topic}")
            seen.add(key)
            cases.append({
                "id": f"{topic}-{index}",
                "text": text,
                "expected_subcategory": topic,
                "expected_queue": decision.split("+")[0],
                "expected_hitl_review": decision in {"HITL", "L2+HITL"},
            })
    return cases


def check_no_example_overlap(cases: list[dict], dataset: Path = DATASET) -> None:
    def normalized(text):
        return template_key(text).rstrip(".!?")

    benchmark = {normalized(row["text"]) for row in cases}
    old_examples = {normalized(text) for text in EXAMPLES.values()}
    old_examples.update(normalized(topic.title) for topic in TOPICS_BY_ID.values())
    old_examples.update(normalized(text) for _, _, _, text in NEW_TOPIC_CASES)
    old_examples.update(normalized(text) for text, _ in training_examples())
    # Also allow reproducing historical reports without comparing a set to itself or a later set.
    prior_datasets = DEVELOPMENT_DATASETS
    if dataset.resolve() in DEVELOPMENT_DATASETS:
        prior_datasets = DEVELOPMENT_DATASETS[:DEVELOPMENT_DATASETS.index(dataset.resolve())]
    for prior in prior_datasets:
        old_examples.update(normalized(row["text"]) for row in load_cases(prior))
    with DEFAULT_DATASET.open(encoding="utf-8") as stream:
        old_examples.update(normalized(row["text"]) for row in map(json.loads, stream))
    overlap = benchmark & old_examples
    if overlap:
        raise ValueError(f"Found {len(overlap)} overlaps with existing datasets or fixtures")


def has_hitl_task(work_items: list[dict]) -> bool:
    """Confirm that the plan has an actionable or correctly gated HITL step."""
    ready_l2 = {item["step_id"] for item in work_items if item["queue"] == "L2" and item["state"] == "ready"}
    return any(
        item["queue"] == "HITL" and (
            item["state"] == "ready"
            or item["state"] == "blocked_pending_l2" and item.get("depends_on") in ready_l2
        )
        for item in work_items
    )


def field_stats(rows, expected, predicted, labels):
    truth = [r[expected] for r in rows]
    predictions = [r[predicted] for r in rows]
    p, r, f1, support = precision_recall_fscore_support(
        truth, predictions, labels=labels, zero_division=0
    )
    return [
        {"label": label, "precision": float(p[i]), "recall": float(r[i]),
         "f1": float(f1[i]), "support": int(support[i])}
        for i, label in enumerate(labels)
    ], float(f1.mean()), float(accuracy_score(truth, predictions))


def write_csv(name, rows, fieldnames=None):
    with (REPORT_DIR / name).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames or list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def evaluate(dataset: Path = DATASET, output_stem: str | None = None):
    if output_stem is None:
        if dataset.resolve() in DEVELOPMENT_DATASETS:
            version = DEVELOPMENT_DATASETS.index(dataset.resolve()) + 1
            output_stem = f"knowledge_v{version}_development"
        else:
            output_stem = dataset.stem
    cases = load_cases(dataset)
    check_no_example_overlap(cases, dataset)
    rows = []
    for case in cases:
        routed = process_message(case["text"])
        classification = routed["classification"] or {}
        work_items = routed["work_items"]
        rows.append({
            **case,
            "predicted_subcategory": classification.get("subcategory") or UNRESOLVED,
            "predicted_queue": routed["first_queue"],
            "predicted_hitl_review": has_hitl_task(work_items),
            "reason": routed["reason"],
            "topic_match_method": (classification.get("knowledge_topic") or {}).get("match_method"),
            "operation_intent": classification.get("operation_intent"),
            "work_items": json.dumps(work_items, ensure_ascii=False),
        })

    topic_stats, topic_macro, topic_accuracy = field_stats(
        rows, "expected_subcategory", "predicted_subcategory", tuple(TOPICS_BY_ID)
    )
    queue_stats, queue_macro, queue_accuracy = field_stats(rows, "expected_queue", "predicted_queue", QUEUES)
    matrix = confusion_matrix([r["expected_queue"] for r in rows], [r["predicted_queue"] for r in rows], labels=QUEUES)
    misses = [r for r in rows if r["expected_hitl_review"] and not r["predicted_hitl_review"]]
    direct_misses = [r for r in rows if r["expected_queue"] == "HITL" and r["predicted_queue"] != "HITL"]
    critical_count = sum(r["expected_hitl_review"] for r in rows)
    expected_hitl_count = sum(r["expected_queue"] == "HITL" for r in rows)
    unresolved = sum(r["predicted_subcategory"] == UNRESOLVED for r in rows)
    extra_hitl = [r for r in rows if r["predicted_queue"] == "HITL" and r["expected_queue"] != "HITL"]
    unknown_hitl = sum(r["reason"] == "knowledge_topic_unresolved" for r in extra_hitl)
    by_similarity = sum(r["topic_match_method"] == "example_similarity" for r in rows)

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    write_csv(f"{output_stem}_predictions.csv", rows)
    write_csv(f"{output_stem}_topic_metrics.csv", topic_stats)
    write_csv(f"{output_stem}_critical_misses.csv", misses, list(rows[0]))
    write_csv(f"{output_stem}_direct_hitl_misses.csv", direct_misses, list(rows[0]))

    def percent(value):
        return f"{value * 100:.2f}%"

    critical_recall = percent(1 - len(misses) / critical_count) if critical_count else "—"
    matrix_lines = [f"| {stats['label']} | {a} | {b} | {c} | {percent(stats['precision'])} | "
                    f"{percent(stats['recall'])} | {percent(stats['f1'])} |"
                    for stats, (a, b, c) in zip(queue_stats, matrix)]
    confused = Counter((r["expected_subcategory"], r["predicted_subcategory"]) for r in rows
                       if r["expected_subcategory"] != r["predicted_subcategory"])
    report = [
        "# Проверочная выборка по полной таксономии базы знаний", "",
        f"{len(rows)} вручную составленных синтетических обращений по {len(topic_stats)} подкатегориям.",
        f"Набор `{dataset.name}`.",
        ("Выборка использована для разработки и регрессионной проверки."
         if dataset.resolve() in DEVELOPMENT_DATASETS else
         "Проверено отсутствие совпадений с предыдущими выборками, использованными для разработки."),
        "Совпадений после нормализации чисел и текста с исходным датасетом, примерами обучения модели намерений "
        "и прежними проверочными примерами нет." + (" Также проверено отсутствие совпадений с V1."
                                                     if dataset.resolve() != DATASET else ""),
        "Эталонная очередь и обязательность решения HITL размечены раздельно. `L2+HITL` означает, что специалист "
        "сначала проверяет сведения, после чего отдельная задача требует решения человека.", "",
        "| Метрика | Значение |", "|---|---:|",
        f"| Macro-F1 подкатегорий | {percent(topic_macro)} |",
        f"| Доля верных подкатегорий | {percent(topic_accuracy)} |",
        f"| Macro-F1 первых очередей | {percent(queue_macro)} |",
        f"| Доля верных первых очередей | {percent(queue_accuracy)} |",
        f"| Неопределённая подкатегория | {unresolved} из {len(rows)} |",
        f"| Подкатегория выбрана по сходству формулировок | {by_similarity} |",
        f"| Критичные обращения без задачи HITL | {len(misses)} из {critical_count} |",
        f"| Критичные с задачей HITL | {critical_recall} |",
        f"| Обязательные немедленные HITL, направленные в другую очередь | {len(direct_misses)} из {expected_hitl_count} |",
        f"| Все лишние немедленные HITL | {len(extra_hitl)} |",
        f"| Лишние немедленные HITL из-за неопознанной темы | {unknown_hitl} из {len(extra_hitl)} |",
        "", "## Матрица первых очередей", "",
        "| Эталон | L1 | L2 | HITL | Точность | Полнота | F1 |",
        "|---|---:|---:|---:|---:|---:|---:|", *matrix_lines,
        "", "## Пропуски обязательной проверки HITL", "",
    ]
    if misses:
        report.extend(("| ID | Формулировка | Ожидалось | Получено | Сработало |", "|---|---|---|---|---|"))
        report.extend(f"| `{r['id']}` | {r['text']} | {r['expected_queue']} + проверка | {r['predicted_queue']} | `{r['reason']}` |" for r in misses)
    else:
        report.append("Пропусков нет.")
    report.extend(("", "## Частые ошибки по подкатегориям", "",
                   "| Эталон | Предсказано | Случаев |", "|---|---|---:|"))
    report.extend(f"| `{a}` | `{b}` | {count} |" for (a, b), count in confused.most_common(20))
    report.extend(("", "`__unresolved__` учитывается как ошибка по фактическому классу. "
                    "Macro-F1 взят по всем 89 подкатегориям и отдельно по трём первым очередям. "
                    "Эти показатели относятся к новой синтетической выборке, а не к старому размеченному набору.", ""))
    (REPORT_DIR / f"{output_stem}.md").write_text("\n".join(report), encoding="utf-8")
    return {
        "examples": len(rows), "topics": len(topic_stats), "topic_macro_f1": topic_macro,
        "topic_accuracy": topic_accuracy, "queue_macro_f1": queue_macro, "queue_accuracy": queue_accuracy,
        "queue_stats": queue_stats, "queue_confusion": matrix.tolist(), "unresolved": unresolved,
        "critical": critical_count, "critical_misses": len(misses), "immediate_hitl": expected_hitl_count,
        "immediate_hitl_misses": len(direct_misses), "extra_immediate_hitl": len(extra_hitl),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--output-stem")
    args = parser.parse_args()
    print(json.dumps(evaluate(args.dataset, args.output_stem), indent=2, ensure_ascii=False))
