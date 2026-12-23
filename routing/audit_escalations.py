"""Compare excess escalations from a saved evaluation with the current run."""

import argparse
import csv
from collections import Counter
from pathlib import Path

try:
    from .evaluate_dataset import PREDICTIONS_PATH, REPORT_DIR, evaluate
except ImportError:
    from evaluate_dataset import PREDICTIONS_PATH, REPORT_DIR, evaluate


def read_predictions(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return {row["request_id"]: row for row in csv.DictReader(stream)}


def classify_outcome(current):
    reason = current["routing_reason"]
    if current["predicted_resolution_type"] == "l2" and reason == "missing_topic_requires_clarification":
        return "corrected", "missing_topic", "ТЗ §6: уточнить неоднозначный запрос"
    if current["predicted_resolution_type"] == "escalated":
        if reason == "priority_client_requires_human":
            return "mandatory", "priority_segment", "ТЗ §4: VIP и private"
        if reason == "financial_or_irreversible_action":
            mixed = current["true_subcategory"] == "multilingual"
            risk = "mixed_language_operation" if mixed else "financial_operation"
            return "mandatory", risk, "ТЗ §4: финансовое действие или изменение продукта"
        if reason == "complaint_or_legal" or (
            reason == "sensitive_category" and current["true_category"] == "complaint"
        ):
            return "mandatory", "complaint", "ТЗ §4: жалоба или претензия"
        if reason == "suspected_fraud":
            return "mandatory", "suspected_fraud", "ТЗ §4 и регламент обращений §4: подозрение на мошенничество"
    return "needs_manual_review", reason, ""


def write_audit(before, after):
    if before.keys() != after.keys():
        raise ValueError("Both evaluations must cover the same request IDs")
    audited = []
    for request_id, previous in before.items():
        if previous["predicted_resolution_type"] != "escalated" or previous["true_resolution_type"] == "escalated":
            continue
        current = after[request_id]
        status, rule, source = classify_outcome(current)
        audited.append({
            "request_id": request_id,
            "dataset_resolution": previous["true_resolution_type"],
            "dataset_subcategory": previous["true_subcategory"],
            "previous_route": previous["predicted_resolution_type"],
            "previous_reason": previous["routing_reason"],
            "current_route": current["predicted_resolution_type"],
            "current_reason": current["routing_reason"],
            "audit_status": status,
            "audit_rule": rule,
            "source": source,
        })
    if not audited:
        raise ValueError("No excess escalations in the previous predictions")
    path = REPORT_DIR / "escalation_audit.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(audited[0]))
        writer.writeheader()
        writer.writerows(audited)
    print(f"Audit: {path}")
    print(Counter(row["audit_status"] for row in audited))
    print(Counter(row["audit_rule"] for row in audited))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True, help="Previous predictions CSV")
    args = parser.parse_args()
    before = read_predictions(args.before)
    evaluate()
    write_audit(before, read_predictions(PREDICTIONS_PATH))


if __name__ == "__main__":
    main()
