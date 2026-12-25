"""Internal HTTP service for message routing."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import BaseModel, Field
from .knowledge_matcher import local_encoder, encode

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


class EmbeddingRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=256)


@app.post("/v1/embeddings")
def embeddings(body: EmbeddingRequest):
    from fastapi import HTTPException

    if any(len(text) > 4000 for text in body.texts):
        raise HTTPException(400, "Text too long")
    encoder = local_encoder()
    if encoder is None:
        raise HTTPException(503, "Encoder unavailable")
    return {"vectors": encode(encoder, body.texts).tolist()}
