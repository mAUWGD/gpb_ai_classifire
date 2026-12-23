from app.metrics import evaluate, macro_f1, percentile


def test_macro_f1_perfect():
    assert macro_f1(["a", "b"], ["a", "b"]) == 1.0


def test_macro_f1_counts_missed_class_as_zero():
    # класс a: precision 2/3, recall 1, F1 0.8; класс b не предсказан: F1 0. Среднее 0.4
    assert round(macro_f1(["a", "a", "b"], ["a", "a", "a"]), 3) == 0.4


def test_percentile_basic():
    assert percentile([1, 2, 3, 4, 100], 50) == 3
    assert percentile([1, 2, 3, 4, 100], 95) == 100


def test_false_resolve_and_containment():
    gold = {
        "1": {"request_id": "1", "category": "a", "subcategory": "x", "priority": "low", "resolution_type": "auto"},
        "2": {"request_id": "2", "category": "a", "subcategory": "x", "priority": "low", "resolution_type": "l2"},
    }
    pred = [
        {"request_id": "1", "category": "a", "subcategory": "x", "decision": "auto", "latency_ms": 10, "cost_usd": 0.1},
        {"request_id": "2", "category": "a", "subcategory": "x", "decision": "auto", "latency_ms": 20, "cost_usd": 0.1},
    ]
    r = evaluate(gold, pred)
    assert r["containment"] == 1.0
    assert r["false_resolve"] == 0.5


def test_critical_recall():
    gold = {"1": {"request_id": "1", "category": "f", "subcategory": "f", "priority": "critical",
                  "resolution_type": "escalated"}}
    pred = [{"request_id": "1", "category": "f", "subcategory": "f", "decision": "escalated",
             "latency_ms": 1, "cost_usd": 0}]
    assert evaluate(gold, pred)["critical_recall"] == 1.0


def test_coverage_reports_missing_predictions():
    gold = {"1": {"request_id": "1", "category": "a", "subcategory": "x", "priority": "low", "resolution_type": "auto"},
            "2": {"request_id": "2", "category": "a", "subcategory": "x", "priority": "low", "resolution_type": "auto"}}
    pred = [{"request_id": "1", "category": "a", "subcategory": "x", "decision": "auto", "latency_ms": 1, "cost_usd": 0}]
    assert evaluate(gold, pred)["coverage"] == 0.5
