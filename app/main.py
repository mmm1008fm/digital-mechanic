import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.diagnostics import diagnostic_router
from app.diagnostics.adapter import (
    DemoAdapter,
    DiagnosticAdapter,
    DiagnosticError,
    DiagnosticNotFound,
    DiagnosticUnavailable,
    InvalidDiagnosticResult,
)
from app.storage.snapshots import SnapshotStore


DIAGNOSTIC_ERRORS = {
    DiagnosticNotFound: (404, "not_found", "Машина или сессия не найдена.", False),
    InvalidDiagnosticResult: (502, "invalid_ml_result", "Сервис диагностики вернул неверный результат.", False),
    DiagnosticUnavailable: (503, "ml_unavailable", "Сервис диагностики недоступен. Повторите загрузку.", True),
}


def error_response(status: int, code: str, message: str, retryable: bool = False) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message, "retryable": retryable}},
    )


def create_app(
    adapter: DiagnosticAdapter | None = None, db_path: Path | None = None
) -> FastAPI:
    if adapter is None:
        adapter = DemoAdapter()
    if db_path is None:
        db_path = Path(os.environ.get("DIGITAL_MECHANIC_DB", "data/digital-mechanic.sqlite3"))
    store = SnapshotStore(db_path)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        store.initialize()
        yield

    application = FastAPI(title="Цифровой механик", lifespan=lifespan)

    @application.exception_handler(DiagnosticError)
    async def handle_diagnostic_error(_: Request, error: DiagnosticError) -> JSONResponse:
        return error_response(*DIAGNOSTIC_ERRORS[type(error)])

    @application.exception_handler(RequestValidationError)
    async def handle_invalid_input(_: Request, __: RequestValidationError) -> JSONResponse:
        return error_response(422, "invalid_input", "Проверьте входные поля запроса.")

    application.include_router(diagnostic_router(adapter, store))
    return application


app = create_app()
