"""Verify the full support workflow against a running Compose stack."""

import argparse
from time import monotonic, sleep
from uuid import uuid4

import httpx


CASES = (
    ("faq", "Как заказать выписку по счёту?", "auto"),
    ("fraud", "С карты списали деньги, операцию не совершал.", "escalated"),
    ("procedure", "Как правильно вернуть деньги за покупку по карте?", "l2"),
)


def wait_for_result(client: httpx.Client, request_id: str) -> dict:
    deadline = monotonic() + 25
    while monotonic() < deadline:
        result = client.get(f"/v1/requests/{request_id}").raise_for_status().json()
        if result["status"] == "done":
            return result
        if result["status"] == "failed":
            raise RuntimeError(f"The worker failed to process {request_id}.")
        sleep(0.25)
    raise TimeoutError(f"The worker did not finish {request_id}.")


def check_case(client: httpx.Client, label: str, text: str, expected: str) -> None:
    headers = {"Idempotency-Key": f"smoke-{uuid4().hex}"}
    payload = {"channel": "web_chat", "text": text}
    first = client.post("/v1/requests", headers=headers, json=payload).raise_for_status().json()
    repeat = client.post("/v1/requests", headers=headers, json=payload).raise_for_status().json()
    if first["request_id"] != repeat["request_id"]:
        raise RuntimeError("The intake API did not reuse the idempotency key.")
    result = wait_for_result(client, first["request_id"])
    if result["decision"] != expected:
        raise RuntimeError(f"{label}: expected {expected}, received {result['decision']}.")
    reply = result.get("reply") or {}
    if set(reply) != {"text"} or not reply["text"]:
        raise RuntimeError("The client reply must contain only the answer text.")
    if expected == "auto":
        thread = client.get(f"/v1/conversations/{first['conversation_id']}").raise_for_status().json()
        if not any(message["author"] == "agent" and message["text"] == reply["text"]
                   for message in thread["messages"]):
            raise RuntimeError("The chat history did not preserve the FAQ answer.")
        if any("sources" in message for message in thread["messages"]):
            raise RuntimeError("Client chat history contains internal sources.")
    if expected in {"l2", "escalated"} and not result["ticket_id"]:
        raise RuntimeError(f"{label}: missing human-review ticket.")
    if label == "fraud" and result.get("escalation_reason") != "suspected_fraud":
        raise RuntimeError("The worker did not preserve the fraud escalation reason.")
    print(f"{label}: {expected}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--client-id", default="CLI-237683")
    args = parser.parse_args()
    with httpx.Client(base_url=args.url, headers={"X-Client-Id": args.client_id}, timeout=5) as client:
        client.get("/health").raise_for_status()
        for case in CASES:
            check_case(client, *case)


if __name__ == "__main__":
    main()
