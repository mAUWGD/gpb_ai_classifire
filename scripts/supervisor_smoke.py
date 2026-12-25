"""Verify Supervisor via the running API and worker on the checklist stack."""
import argparse

import httpx

from scripts import checklist


def verify(port):
    with httpx.Client(base_url=f"http://127.0.0.1:{port}/v1", trust_env=False) as api:
        checklist.api = api
        result, trace, _ = checklist.send(
            "Рассчитайте доход по вкладу 100 000 ₽ под 12% годовых с 01.01.2026 по 01.07.2026 без капитализации")
        assert result["decision"] == "auto" and "5950,68" in result["reply"]["text"]
        details = trace["steps"][1]["output_masked"]["supervisor"]
        assert details["status"] == "PASS" and details["calculations"][0]["result"]["income"] == "5950.68"
        result, trace, _ = checklist.send(
            "Как заказать выписку по счёту? Что такое льготный период по кредитной карте?")
        details = trace["steps"][1]["output_masked"]["supervisor"]
        assert result["decision"] == "auto" and len(details["intents"]) == 2
        result, _, _ = checklist.send("Рассчитайте доход вклада 100 000 ₽")
        assert result["decision"] == "clarify"
        continuation, _, _ = checklist.send("12% годовых с 01.01.2026 по 01.07.2026 без капитализации",
                                             conversation=result["conversation_id"])
        assert continuation["decision"] == "auto" and "5950,68" in continuation["reply"]["text"]
        risky, _, ticket = checklist.send(
            "Рассчитайте доход вклада 100 000 ₽. С карты списали деньги, операцию не совершал.")
        assert risky["decision"] in {"escalated", "l2"} and ticket
        print("Supervisor API, worker, trace and history OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18080)
    verify(parser.parse_args().port)
