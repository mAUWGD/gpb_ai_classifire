import os
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from app import api, auth, batch_api, client_auth, main, realtime, sla, ws
from app.db import get_session
from app.models import ClientSession
from app.pipeline import delivery, worker

SCHEMA_FILES = sorted((Path(__file__).resolve().parents[2] / "db" / "init").glob("*.sql"))


@pytest.fixture
def postgres():
    dsn = os.getenv("TEST_API_DATABASE_URL")
    if not dsn:
        pytest.skip("set TEST_API_DATABASE_URL to a PostgreSQL database with permission to create schemas")
    url = make_url(dsn)
    if url.get_backend_name() != "postgresql":
        pytest.fail("TEST_API_DATABASE_URL must point to PostgreSQL")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"backend_test_{uuid4().hex}"
    control = create_engine(url, isolation_level="AUTOCOMMIT")
    isolated = None
    created = False
    try:
        with control.connect() as conn:
            conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
            created = True
        isolated = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
        with isolated.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            for path in SCHEMA_FILES:
                conn.exec_driver_sql(path.read_text(encoding="utf-8"))
        ClientSession.__table__.create(isolated)
        yield isolated
    finally:
        if isolated is not None:
            isolated.dispose()
        try:
            if created:
                with control.connect() as conn:
                    conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        finally:
            control.dispose()


@pytest.fixture
def backend(postgres, monkeypatch):
    sessions = sessionmaker(postgres, class_=Session, expire_on_commit=False)

    def get_test_session():
        with sessions() as session:
            yield session

    # TestClient is used without lifespan so the normal PG listener stays off.
    monkeypatch.setitem(main.app.dependency_overrides, get_session, get_test_session)
    for module in (realtime, sla, ws, delivery, worker):
        monkeypatch.setattr(module, "SessionLocal", sessions)
    monkeypatch.setattr(main, "engine", postgres)
    monkeypatch.setattr(worker, "engine", postgres)
    monkeypatch.setattr(client_auth, "CLIENT_PASSWORD_HASH", "")
    monkeypatch.setattr(client_auth, "DEMO_MODE", True)
    monkeypatch.setattr(client_auth, "DEMO_TRUST_CLIENT_HEADER", True)
    monkeypatch.setattr(auth, "_STATIC_TOKENS", {
        "test-operator": {"name": "Operator", "role": "operator_l2"},
        "test-lead": {"name": "Lead", "role": "operator_l2_lead"},
    })
    monkeypatch.setattr(api, "INTEGRATION_TOKEN", "test-integration")
    monkeypatch.setattr(batch_api, "BATCH_TOKEN", "test-batch")

    http = TestClient(main.app, base_url="https://testserver")
    try:
        yield http, sessions
    finally:
        http.close()
