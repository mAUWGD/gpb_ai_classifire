"""Экспорт JSON Schema контракта агента: python scripts/export_agent_schema.py -> docs/agent_*.schema.json"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.pipeline.contract import AgentRequest, AgentResponse  # noqa: E402

for name, model in (("agent_request", AgentRequest), ("agent_response", AgentResponse)):
    path = os.path.join(ROOT, "docs", f"{name}.schema.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(model.model_json_schema(), fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print("written", path)
