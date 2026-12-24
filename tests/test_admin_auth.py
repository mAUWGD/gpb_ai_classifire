import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import admin_service, auth
from app.db import get_session
from app.main import app


ADMIN_USERS = "/v1/admin/users"


def test_admin_users_declares_bearer_auth_in_openapi():
    exported = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
    for spec in (app.openapi(), json.loads(exported.read_text(encoding="utf-8"))):
        bearer = spec["components"]["securitySchemes"]["BearerAuth"]
        assert bearer["type"] == "http"
        assert bearer["scheme"] == "bearer"

        operation = spec["paths"][ADMIN_USERS]["post"]
        assert operation["security"] == [{"BearerAuth": []}]
        assert all(param["name"].lower() != "authorization" for param in operation.get("parameters", []))


@pytest.mark.parametrize(("header", "status"), [
    (None, 401),
    ("Basic test-admin", 401),
    ("Bearer", 401),
    ("Bearer unknown-token", 401),
    ("Bearer test-operator", 403),
    ("Bearer test-admin", 201),
])
def test_admin_create_user_enforces_bearer_and_admin_role(monkeypatch, header, status):
    session = Mock()
    session.scalar.return_value = None
    monkeypatch.setitem(app.dependency_overrides, get_session, lambda: session)
    monkeypatch.setattr(auth, "ADMIN_BOOTSTRAP_TOKEN", "test-admin")
    monkeypatch.setattr(auth, "_STATIC_TOKENS", {
        "test-operator": {"name": "Operator", "role": "operator_l2"},
    })
    create_user = Mock(return_value={"user_id": "test-user"})
    monkeypatch.setattr(admin_service, "create_user", create_user)

    headers = {"Authorization": header} if header else {}
    response = TestClient(app).post(
        ADMIN_USERS, json={"name": "Test user", "role": "demo"}, headers=headers,
    )
    assert response.status_code == status
    if status == 201:
        create_user.assert_called_once_with(
            session, auth.Operator(name="bootstrap", role="admin", user_id="bootstrap"), None, "Test user", "demo",
        )
    else:
        create_user.assert_not_called()
        assert response.json()["error"]["code"] == ("unauthorized" if status == 401 else "forbidden")
