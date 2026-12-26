import json

import httpx
import pytest

from scripts.run_batch import load_dataset, run_batch


@pytest.mark.parametrize("extension,content", [
    ("json", '[{"request_id":"r1","client_id":"c1","channel":"web_chat","text":"Выписка"}]'),
    ("jsonl", '{"request_id":"r1","client_id":"c1","channel":"web_chat","text":"Выписка"}'),
    ("csv", "request_id,client_id,channel,text\nr1,c1,web_chat,Выписка"),
])
def test_dataset_normalization(tmp_path, extension, content):
    path = tmp_path / f"dataset.{extension}"
    path.write_text(content, encoding="utf-8-sig")
    payload = load_dataset(path)
    assert json.loads(payload)["text"] == "Выписка"
    assert load_dataset(path) == payload
    assert json.loads(load_dataset(path, "new"))["_batch_run_id"] == "new"


def test_submit_poll_and_save(tmp_path):
    paths = []
    row = {"request_id": "r1", "decision": "auto", "reply_text": "Выписка"}

    def handle(request):
        paths.append(request.url.path)
        assert request.headers["X-Batch-Token"] == "test"
        if request.method == "POST":
            assert b"input.jsonl" in request.content
            return httpx.Response(202, json={"job_id": "job_1", "total": 1})
        if request.url.path.endswith("/result"):
            return httpx.Response(200, text=json.dumps(row, ensure_ascii=False) + "\n")
        return httpx.Response(200, json={"total": 1, "done": 1, "failed": 0, "status": "done"})

    output = tmp_path / "predictions.json"
    with httpx.Client(base_url="http://test/v1/", headers={"X-Batch-Token": "test"},
                      transport=httpx.MockTransport(handle)) as client:
        assert run_batch(client, b'{"request_id":"r1"}\n', output, 0.1, 10)["done"] == 1
    assert paths == ["/v1/batch", "/v1/batch/job_1", "/v1/batch/job_1/result"]
    assert json.loads(output.read_text(encoding="utf-8")) == [row]
