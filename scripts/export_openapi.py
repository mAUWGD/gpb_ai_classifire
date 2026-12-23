"""Экспорт OpenAPI для фронта: python scripts/export_openapi.py -> docs/openapi.json"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.main import app  # noqa: E402

out = os.path.join(ROOT, "docs", "openapi.json")
with open(out, "w", encoding="utf-8") as fh:
    json.dump(app.openapi(), fh, ensure_ascii=False, indent=2)
print("written", out, "paths:", len(app.openapi()["paths"]))
