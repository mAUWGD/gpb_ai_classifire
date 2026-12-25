"""Expose only the public tariff table from the support handbook."""
from functools import lru_cache
from pathlib import Path
import re


TERMS_PATH = "/v1/public/card-tariffs"
RATE_CLARIFICATION = "По какому продукту вы хотите узнать ставку? Укажите название вклада или кредита."


@lru_cache(maxsize=1)
def card_tariffs():
    path = Path(__file__).resolve().parents[2] / "source/knowledge_base.md"
    if not path.is_file():
        return None
    lines = path.read_text(encoding="utf-8").splitlines()
    date_line = next((i for i, line in enumerate(lines) if line.startswith("- вступает в силу с ")), None)
    start = next((i for i, line in enumerate(lines) if line.startswith("| Параметр | «Стандарт» | «Премиум» |")), None)
    if start is None or date_line is None:
        return None
    date = re.search(r"\d\d\.\d\d\.\d{4}", lines[date_line])
    rows = []
    for line in lines[start:]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) != 3:
            return None
        rows.append(cells)
    if not date or len(rows) < 4 or rows[3][0] != "Обслуживание в месяц":
        return None
    return date[0], [rows[0], *rows[2:]], [
        f"source/knowledge_base.md#L{start + 1}-L{start + len(rows)}", f"source/knowledge_base.md#L{date_line + 1}",
    ]
