"""Метрики по размеченной части датасета. Чистые функции, без БД.

Определения:
- macro-F1 по категории и подкатегории: среднее F1 по классам, присутствующим в эталоне.
- containment: доля обращений, которые агент закрыл автоответом.
- false-resolve: среди автоответов доля тех, что эталон не закрывает автоматически (resolution_type != auto).
- critical recall: доля критичных обращений (эталон escalated или priority critical), которые ушли в l2 или escalated.
- p50/p95 задержки и средняя стоимость по трейсам.
"""

from collections import Counter
from typing import Any


def macro_f1(gold: list[str], pred: list[str]) -> float:
    scores = []
    for cls in set(gold):
        tp = sum(1 for g, p in zip(gold, pred) if g == cls and p == cls)
        fp = sum(1 for g, p in zip(gold, pred) if g != cls and p == cls)
        fn = sum(1 for g, p in zip(gold, pred) if g == cls and p != cls)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        scores.append(2 * precision * recall / (precision + recall) if precision + recall else 0.0)
    return sum(scores) / len(scores) if scores else 0.0


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = max(0, min(len(s) - 1, round(p / 100 * (len(s) - 1))))
    return float(s[k])


def evaluate(gold_rows: dict[str, dict[str, Any]], pred_rows: list[dict[str, Any]]) -> dict[str, Any]:
    pred_map = {p["request_id"]: p for p in pred_rows}
    joined = [(gold_rows[rid], pred_map[rid]) for rid in gold_rows if rid in pred_map]
    report: dict[str, Any] = {
        "gold_rows": len(gold_rows),
        "predicted_rows": len(pred_rows),
        "joined_rows": len(joined),
        "coverage": round(len(joined) / len(gold_rows), 4) if gold_rows else 0.0,
    }
    if not joined:
        return report

    report["macro_f1_category"] = round(macro_f1(
        [g["category"] for g, _ in joined],
        [p.get("category") or "__none__" for _, p in joined],
    ), 4)
    report["macro_f1_subcategory"] = round(macro_f1(
        [g["subcategory"] for g, _ in joined],
        [p.get("subcategory") or "__none__" for _, p in joined],
    ), 4)

    auto = [(g, p) for g, p in joined if p.get("decision") == "auto"]
    report["containment"] = round(len(auto) / len(joined), 4)
    report["false_resolve"] = round(
        sum(1 for g, _ in auto if g.get("resolution_type") != "auto") / len(auto), 4
    ) if auto else 0.0

    critical = [(g, p) for g, p in joined if g.get("resolution_type") == "escalated" or g.get("priority") == "critical"]
    report["critical_rows"] = len(critical)
    report["critical_recall"] = round(
        sum(1 for _, p in critical if p.get("decision") in ("l2", "escalated")) / len(critical), 4
    ) if critical else None

    latencies = [float(p.get("latency_ms") or 0) for _, p in joined]
    report["latency_ms_p50"] = percentile(latencies, 50)
    report["latency_ms_p95"] = percentile(latencies, 95)
    readiness = [float(p["first_reply_ready_ms"]) for _, p in joined if p.get("first_reply_ready_ms") is not None]
    if readiness:
        report["first_reply_ready_rows"] = len(readiness)
        report["first_reply_ready_ms_p50"] = percentile(readiness, 50)
        report["first_reply_ready_ms_p95"] = percentile(readiness, 95)
    report["cost_usd_per_request"] = round(
        sum(float(p.get("cost_usd") or 0) for _, p in joined) / len(joined), 6
    )

    report["decision_matrix"] = {
        f"{k[0]}->{k[1]}": v
        for k, v in Counter((g.get("resolution_type"), p.get("decision")) for g, p in joined).items()
    }
    return report
