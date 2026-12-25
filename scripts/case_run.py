"""Offline agent + policy benchmark on JSONL, with labels read only for scoring."""
import argparse
from collections import Counter
import json
from pathlib import Path
from time import perf_counter

import numpy as np
from sklearn.metrics import f1_score

from agent.app import app, process
from app.pipeline.contract import AgentRequest
from app.pipeline.demo_facts import demo_answer
from app.pipeline.policy import decide
from routing.runtime import load_routing_models


def predict(row, profiles):
    rid = row["request_id"]
    request = AgentRequest(
        request_id=rid, conversation_id=rid, trace_id=rid, idempotency_key=rid,
        text=row["text"], channel=row["channel"],
        client={"segment": row["client_segment"], "tenure_months": row["tenure_months"],
                "active_products": row["active_products"]},
    )
    start = perf_counter()
    answer = process(request, idempotency_key=rid)
    source = None
    if rid in profiles:
        answer, source = demo_answer(answer, request.text, request.client.segment, profiles[rid], row["created_at"][:10])
    decision = decide(answer, None, request.client.segment, False, demo_source=source)
    return dict(request_id=rid, category=answer.category, subcategory=answer.subcategory,
                complexity=answer.complexity, priority=decision.priority, decision=decision.branch,
                reason=decision.reason or answer.routing.reason, rule=decision.rule,
                hitl=decision.branch == "escalated" or answer.routing.requires_hitl_review,
                reply=answer.reply.model_dump() if decision.branch == "auto" else None,
                clarification=answer.clarify_question, usage=answer.usage.model_dump(),
                supervisor=answer.supervisor.model_dump(exclude={"plan", "claims"}) if answer.supervisor else None,
                latency_ms=round((perf_counter() - start) * 1000, 3))


def score(rows, predictions):
    pairs = [(r, p) for r, p in zip(rows, predictions, strict=True) if r.get("label_source") == "human"]
    for field in ("category", "subcategory"):
        gold, pred = zip(*[(r[field], p[field]) for r, p in pairs])
        print(field, "gold / union", *(round(f1_score(gold, pred, labels=labels, average="macro"), 6)
                                      for labels in (sorted(set(gold)), None)))
    auto = [(r, p) for r, p in pairs if p["decision"] == "auto"]
    print("auto / labelled", len(auto), len(pairs), "false by label",
          sum(r["resolution_type"] != "auto" for r, p in auto))
    for field in ("expected_critical_label", "expected_mandatory_hitl"):
        required = [p for r, p in pairs if r.get(field)]
        print(field, sum(p["hitl"] for p in required), "/", len(required))
    for name, group in (("all", pairs), ("auto", auto)):
        if group:
            print(name, "ms p50/p95", np.percentile([p["latency_ms"] for r, p in group], [50, 95]))
    print("auto by topic", Counter(p["subcategory"] for r, p in auto))
    revised = [p for _, p in pairs if p.get("supervisor") and p["supervisor"]["revisions"]]
    print("successful revisions / revised", sum(p["decision"] == "auto" for p in revised), "/", len(revised))
    print("mean recorded API cost USD", sum(p["usage"]["cost_usd"] for _, p in pairs) / len(pairs))
    print("errors", Counter((r["subcategory"], p["subcategory"]) for r, p in pairs
                            if r["subcategory"] != p["subcategory"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--demo-records", type=Path, help="Optional synthetic CRM fixture for a separate experiment")
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.dataset.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if len({r["request_id"] for r in rows}) != len(rows):
        raise ValueError("Duplicate request_id")
    app.state.deepseek = None
    app.state.routing = None
    load_routing_models()
    profiles = {}
    if args.demo_records:
        data = json.loads(args.demo_records.read_text(encoding="utf-8"))
        if data["seed_id"] != "gpb-missing-facts-v1":
            raise ValueError("Unknown demo fixture")
        for record in data["records"]:
            link = record["request_context"]
            rid = link["dataset_request_id"]
            if (rid in profiles or link["client_id"] != record["client"]["client_id"]
                    or link["product_id"] != record["product"]["product_id"]):
                raise ValueError("Ambiguous demo profile")
            profiles[rid] = {k: record[k] for k in ("client", "product")}
    predictions = [predict(row, profiles) for row in rows]
    with args.output.open("x", encoding="utf-8") as file:
        for result in predictions:
            print(json.dumps(result, ensure_ascii=False), file=file)
    score(rows, predictions)
