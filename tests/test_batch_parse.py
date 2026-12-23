import pytest

from app.errors import ApiError
from app.batch import job_id_for, parse_rows


def test_jsonl_ignores_gold_labels():
    content = (
        b'{"request_id":"S-1","channel":"web_chat","client_id":"CLI-1","text":"hi",'
        b'"category":"fraud","resolution_type":"auto","label_source":"human"}\n'
    )
    rows = parse_rows(content, "input.jsonl")
    assert len(rows) == 1
    assert not hasattr(rows[0][1], "category")


def test_bad_line_reports_line_number():
    content = b'{"request_id":"S-1","channel":"web_chat","client_id":"CLI-1","text":"hi"}\nnot json\n'
    with pytest.raises(ApiError) as exc:
        parse_rows(content, "input.jsonl")
    assert exc.value.details == {"line": 2}


def test_unknown_channel_rejected():
    content = b'{"request_id":"S-1","channel":"fax","client_id":"CLI-1","text":"hi"}\n'
    with pytest.raises(ApiError):
        parse_rows(content, "input.jsonl")


def test_duplicate_request_ids_rejected():
    line = b'{"request_id":"S-1","channel":"web_chat","client_id":"CLI-1","text":"hi"}\n'
    with pytest.raises(ApiError):
        parse_rows(line + line, "input.jsonl")


def test_job_id_is_content_hash():
    assert job_id_for(b"abc") == job_id_for(b"abc")
    assert job_id_for(b"abc") != job_id_for(b"abd")


def test_csv_parsed():
    content = b"request_id,channel,client_id,text\nS-1,email,CLI-1,hello\n"
    rows = parse_rows(content, "input.csv")
    assert rows[0][1].channel == "email"
