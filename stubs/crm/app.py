"""Заглушка CRM. Чтение для бэкенда (read-only) и отдельный админ-интерфейс для управления тестовыми клиентами.
Данные хранятся в JSON-файле (CRM_DATA_PATH), стартовый набор из fixtures.py."""

import asyncio
import json
import os
import random
import threading
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from fixtures import CLIENTS

DELAY_MS = int(os.getenv("CRM_DELAY_MS", "0"))
FAIL_RATE = float(os.getenv("CRM_FAIL_RATE", "0"))
DATA_PATH = os.getenv("CRM_DATA_PATH", "/tmp/crm_clients.json")
ADMIN_TOKEN = os.getenv("CRM_ADMIN_TOKEN", "dev-crm-admin")

Segment = Literal["mass", "mass_affluent", "premium", "private", "sme"]
_lock = threading.Lock()


def _load() -> dict[str, dict]:
    if os.path.exists(DATA_PATH):
        with open(DATA_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    return {k: dict(v) for k, v in CLIENTS.items()}


_clients: dict[str, dict] = _load()


def _save() -> None:
    tmp = DATA_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(_clients, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, DATA_PATH)


class ClientIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(pattern=r"^CLI-[0-9]{1,12}$")
    client_name: str = Field(min_length=1, max_length=80)
    client_segment: Segment
    tenure_months: int = Field(ge=0, le=1200)
    active_products: list[str] = Field(default_factory=list, max_length=20)


class ClientPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_name: str | None = Field(default=None, min_length=1, max_length=80)
    client_segment: Segment | None = None
    tenure_months: int | None = Field(default=None, ge=0, le=1200)
    active_products: list[str] | None = Field(default=None, max_length=20)


app = FastAPI(title="CRM stub", version="0.2.0")


# ---------- чтение: то, чем пользуется бэкенд ----------

@app.get("/crm/v1/clients/{client_id}")
async def get_client(client_id: str) -> dict:
    if DELAY_MS:
        await asyncio.sleep(DELAY_MS / 1000)
    if FAIL_RATE and random.random() < FAIL_RATE:
        raise HTTPException(status_code=503, detail="crm stub failure")
    client = _clients.get(client_id)
    if client is None:
        raise HTTPException(status_code=404, detail="client not found")
    return client


# ---------- админ-интерфейс (только для демо-данных) ----------

def admin(x_admin_token: str | None = Header(default=None)) -> None:
    if x_admin_token != ADMIN_TOKEN:
        raise HTTPException(status_code=401, detail="admin token required")


@app.get("/crm/v1/admin/clients", dependencies=[Depends(admin)])
def admin_list() -> dict:
    return {"items": sorted(_clients.values(), key=lambda c: c["client_id"])}


@app.get("/crm/v1/admin/clients/{client_id}", dependencies=[Depends(admin)])
def admin_get(client_id: str) -> dict:
    if client_id not in _clients:
        raise HTTPException(status_code=404, detail="client not found")
    return _clients[client_id]


@app.post("/crm/v1/admin/clients", status_code=201, dependencies=[Depends(admin)])
def admin_create(body: ClientIn) -> dict:
    with _lock:
        if body.client_id in _clients:
            raise HTTPException(status_code=409, detail="client exists")
        _clients[body.client_id] = body.model_dump()
        _save()
        return _clients[body.client_id]


@app.patch("/crm/v1/admin/clients/{client_id}", dependencies=[Depends(admin)])
def admin_patch(client_id: str, body: ClientPatch) -> dict:
    with _lock:
        if client_id not in _clients:
            raise HTTPException(status_code=404, detail="client not found")
        _clients[client_id].update(body.model_dump(exclude_unset=True))
        _save()
        return _clients[client_id]


@app.delete("/crm/v1/admin/clients/{client_id}", dependencies=[Depends(admin)])
def admin_delete(client_id: str) -> dict:
    with _lock:
        if client_id not in _clients:
            raise HTTPException(status_code=404, detail="client not found")
        del _clients[client_id]
        _save()
        return {"deleted": client_id}


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
