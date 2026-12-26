"""Submit a dataset to the running support API and download predictions."""

import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

import httpx


def load_dataset(path: Path, run_id: str | None = None) -> bytes:
    """Normalize supported input formats to the batch API's JSONL format."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        if path.suffix.lower() == ".csv":
            rows = list(csv.DictReader(stream))
        elif path.suffix.lower() == ".json":
            rows = json.load(stream)
        elif path.suffix.lower() in (".jsonl", ".ndjson"):
            rows = [json.loads(line) for line in stream if line.strip()]
        else:
            raise ValueError("Поддерживаются .json, .jsonl, .ndjson и .csv")

    if not isinstance(rows, list) or not rows:
        raise ValueError("Файл должен содержать непустой список обращений")
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f"Обращение {number}: ожидался JSON-объект")
        if run_id is not None:
            row["_batch_run_id"] = run_id
    return ("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n").encode("utf-8")


def save_results(path: Path, content: str) -> None:
    rows = [json.loads(line) for line in content.splitlines() if line.strip()]
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as stream:
        if path.suffix.lower() == ".json":
            json.dump(rows, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        elif path.suffix.lower() == ".csv":
            fields = list(dict.fromkeys(key for row in rows for key in row))
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        else:
            stream.write(content)
    temporary.replace(path)


def run_batch(client: httpx.Client, dataset: bytes, output: Path, poll_interval: float, timeout: float) -> dict:
    response = client.post("batch", files={"file": ("input.jsonl", dataset, "application/x-ndjson")})
    response.raise_for_status()
    job = response.json()
    job_id = job["job_id"]
    print(f"Задача {job_id}, обращений: {job['total']}", flush=True)

    deadline = time.monotonic() + timeout
    while True:
        response = client.get(f"batch/{job_id}")
        response.raise_for_status()
        status = response.json()
        print(f"Готово: {status['done']}/{status['total']}, ошибок: {status['failed']}", flush=True)
        if status["status"] == "done":
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"Задача {job_id} ещё выполняется. Повторите команду с тем же файлом и run-id.")
        time.sleep(min(poll_interval, remaining))

    response = client.get(f"batch/{job_id}/result")
    response.raise_for_status()
    save_results(output, response.text)
    return status


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Датасет JSON, JSONL или CSV")
    parser.add_argument("-o", "--output", type=Path, default=Path("predictions.jsonl"),
                        help="Файл результатов: JSONL, JSON или CSV")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000/v1", help="Базовый URL API")
    parser.add_argument("--run-id", help="Новый идентификатор для повторного прогона того же датасета")
    parser.add_argument("--poll-interval", type=float, default=5, help="Интервал проверки статуса, секунд")
    parser.add_argument("--timeout", type=float, default=14400, help="Максимальное ожидание, секунд")
    args = parser.parse_args()
    if args.timeout <= 0 or args.poll_interval <= 0:
        parser.error("timeout и poll-interval должны быть положительными")
    if args.output.suffix.lower() not in (".json", ".jsonl", ".ndjson", ".csv"):
        parser.error("Выходной файл должен иметь расширение .json, .jsonl, .ndjson или .csv")
    if args.input.resolve() == args.output.resolve():
        parser.error("Входной и выходной файлы должны различаться")

    token = os.environ.get("BATCH_TOKEN") or "dev-batch-token"
    try:
        dataset = load_dataset(args.input, args.run_id)
        with httpx.Client(base_url=args.api_url.rstrip("/") + "/", headers={"X-Batch-Token": token},
                          timeout=60) as client:
            status = run_batch(client, dataset, args.output, args.poll_interval, args.timeout)
    except httpx.HTTPStatusError as exc:
        print(f"Ошибка HTTP {exc.response.status_code}: {exc.response.text}", file=sys.stderr)
        return 1
    except (OSError, ValueError, httpx.RequestError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Ожидание остановлено. Сервер продолжает обработку пакета.", file=sys.stderr)
        return 130

    print(f"Результаты сохранены: {args.output}")
    return 1 if status["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
