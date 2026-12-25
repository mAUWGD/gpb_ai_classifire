import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from .admin_api import router as admin_router
from .api import router
from .batch_api import router as batch_router
from .operator_api import router as operator_router
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .client_auth import init_client_sessions, router as client_auth_router
from .config import CLIENT_PASSWORD_HASH
from .db import engine
from .errors import ApiError, api_error_handler, http_exception_handler, unhandled_handler, validation_handler
from .realtime import listen_forever
from .ws import router as ws_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Схема создаётся из db/init/001_schema.sql при первом старте контейнера db.
    if CLIENT_PASSWORD_HASH:
        await asyncio.to_thread(init_client_sessions)
    listener = asyncio.create_task(listen_forever())
    try:
        yield
    finally:
        listener.cancel()


app = FastAPI(title="Intake API", version="0.1.0", lifespan=lifespan)
app.add_exception_handler(ApiError, api_error_handler)
app.add_exception_handler(RequestValidationError, validation_handler)
app.add_exception_handler(StarletteHTTPException, http_exception_handler)
app.add_exception_handler(Exception, unhandled_handler)
app.include_router(client_auth_router)
app.include_router(router)
app.include_router(ws_router)
app.include_router(batch_router)
app.include_router(operator_router)
app.include_router(admin_router)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError:
        raise ApiError(503, "database_unavailable", "База данных недоступна") from None
    return {"status": "ready"}
