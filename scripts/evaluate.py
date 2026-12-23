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
    args = ap.parse_args()

    gold = {
        r["request_id"]: r
        for r in read_jsonl(args.gold)
        if r.get("label_source") == "human" and r.get("category")
    }
    report = evaluate(gold, read_jsonl(args.pred))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
