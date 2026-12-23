from types import SimpleNamespace

from app.pipeline.contract import AgentRequest
from app.pipeline.worker import _agent_payload


def test_worker_payload_matches_documented_request_model():
    """Реальный запрос воркера обязан проходить через модель, которую читает ML-инженер."""
    data = {
        "request_id": "REQ_1", "conversation_id": "conv_1", "channel": "email", "text": "см. вложение",
        "attachments_meta": [{"filename": "a.pdf", "mime_type": "application/pdf", "size_bytes": 5,
                              "source": "email_attachment", "checksum": None, "content_available": False}],
        "history": [{"author": "client", "text": "привет"}, {"author": "agent", "text": "здравствуйте"}],
    }
    crm = SimpleNamespace(client_segment="premium", tenure_months=10, active_products=("debit_card",))
    parsed = AgentRequest.model_validate(_agent_payload(data, crm))
    assert parsed.client.segment == "premium" and len(parsed.attachments_meta) == 1


def test_payload_without_crm_has_no_client():
    data = {"request_id": "R", "conversation_id": "c", "channel": "web_chat", "text": "привет", "history": []}
    assert AgentRequest.model_validate(_agent_payload(data, None)).client is None
