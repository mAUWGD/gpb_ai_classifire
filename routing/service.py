"""Internal HTTP service for message routing."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from .contract import RoutingRequest, RoutingResult
from .main import process_message
from .runtime import load_routing_models


@asynccontextmanager
async def lifespan(_app: FastAPI):
    load_routing_models()
    yield


app = FastAPI(title="GPB Support Routing", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/v1/route", response_model=RoutingResult)
def route(body: RoutingRequest) -> dict:
    return process_message(body.model_dump())
