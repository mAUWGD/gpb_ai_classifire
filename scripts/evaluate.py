"""Отчёт по метрикам. Использование: python scripts/evaluate.py --gold gold.jsonl --pred pred.jsonl
Эталон берётся только из строк с label_source == "human" (как требует кейс)."""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.metrics import evaluate  # noqa: E402


def read_jsonl(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gold", required=True)
    ap.add_argument("--pred", required=True)
    ap.add_argument("--baseline", help="Optional JSONL predictions from the baseline")
    args = ap.parse_args()

    gold = {
        r["request_id"]: r
        for r in read_jsonl(args.gold)
        if r.get("label_source") == "human" and r.get("category")
    }
    predictions = read_jsonl(args.pred)
    report = evaluate(gold, predictions)
    if args.baseline:
        baseline = read_jsonl(args.baseline)
        common = set(gold) & {row["request_id"] for row in predictions} & {row["request_id"] for row in baseline}
        if not common:
            ap.error("the baseline, predictions and gold contain no common request_id")
        comparable_gold = {key: row for key, row in gold.items() if key in common}
        report["comparison"] = {
            "common_rows": len(common),
            "gold_rows": len(gold),
            "candidate": evaluate(comparable_gold, [row for row in predictions if row["request_id"] in common]),
            "baseline": evaluate(comparable_gold, [row for row in baseline if row["request_id"] in common]),
        }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
