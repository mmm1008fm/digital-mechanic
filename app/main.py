import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.diagnostics import diagnostic_router
from app.api.manuals import ManualNotFound, ManualUnavailable, manual_router
from app.diagnostics.adapter import (
    DemoAdapter,
    DiagnosticAdapter,
    DiagnosticError,
    DiagnosticNotFound,
    DiagnosticUnavailable,
    InvalidDiagnosticResult,
)
from app.knowledge.registry import KnowledgeStore
from app.storage.snapshots import SnapshotStore

WEB_ROOT = Path(__file__).resolve().parent / "web"
DEMO_MANUALS = Path(__file__).resolve().parent / "knowledge" / "demo" / "manifest.json"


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
    adapter: DiagnosticAdapter | None = None,
    db_path: Path | None = None,
    knowledge_db: Path | None = None,
    manuals_manifest: Path | None = None,
) -> FastAPI:
    if adapter is None:
        adapter = DemoAdapter()
    if db_path is None:
        db_path = Path(os.environ.get("DIGITAL_MECHANIC_DB", "data/digital-mechanic.sqlite3"))
    store = SnapshotStore(db_path)
    if knowledge_db is None:
        knowledge_db = Path(os.environ.get("DIGITAL_MECHANIC_KNOWLEDGE_DB", db_path.parent / "knowledge.sqlite3"))
    if manuals_manifest is None:
        manuals_manifest = Path(os.environ.get("DIGITAL_MECHANIC_MANUALS", DEMO_MANUALS))
    knowledge = KnowledgeStore(knowledge_db)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        store.initialize()
        knowledge.initialize()
        knowledge.import_manifest(manuals_manifest)
        yield

    application = FastAPI(title="Цифровой механик", lifespan=lifespan)

    @application.exception_handler(DiagnosticError)
    async def handle_diagnostic_error(_: Request, error: DiagnosticError) -> JSONResponse:
        return error_response(*DIAGNOSTIC_ERRORS[type(error)])

    @application.exception_handler(RequestValidationError)
    async def handle_invalid_input(_: Request, __: RequestValidationError) -> JSONResponse:
        return error_response(422, "invalid_input", "Проверьте входные поля запроса.")

    @application.exception_handler(ManualNotFound)
    async def handle_manual_not_found(_: Request, __: ManualNotFound) -> JSONResponse:
        return error_response(404, "not_found", "Редакция или страница руководства не найдена.")

    @application.exception_handler(ManualUnavailable)
    async def handle_manual_unavailable(_: Request, __: ManualUnavailable) -> JSONResponse:
        return error_response(410, "manual_unavailable", "Файл руководства недоступен или не совпадает с реестром.")

    application.include_router(diagnostic_router(adapter, store))
    application.include_router(manual_router(knowledge))
    application.mount("/", StaticFiles(directory=WEB_ROOT, html=True), name="web")
    return application


app = create_app()
