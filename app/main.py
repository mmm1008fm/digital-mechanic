import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.chat import chat_router
from app.api.diagnostics import diagnostic_router
from app.api.errors import ApiError, error_response
from app.api.questions import question_router
from app.api.workorders import workorder_router
from app.diagnostics.adapter import (
    DEMO_VEHICLE,
    DemoAdapter,
    DiagnosticAdapter,
    DiagnosticError,
    DiagnosticNotFound,
    DiagnosticUnavailable,
    InvalidDiagnosticResult,
)
from app.diagnostics.assessment import Assessor, manual_assessor
from app.diagnostics.neurodvs import NeuroDvsAdapter
from app.knowledge.registry import STATUSES, KnowledgeStore
from app.knowledge.search import applicable_revisions
from app.storage.snapshots import SnapshotStore
from app.storage.workorders import WorkorderStore


DEMO_MANIFEST = Path(__file__).parent / "knowledge" / "demo" / "manifest.json"

DIAGNOSTIC_ERRORS = {
    DiagnosticNotFound: (404, "not_found", "Машина или сессия не найдена.", False),
    InvalidDiagnosticResult: (502, "invalid_ml_result", "Сервис диагностики вернул неверный результат.", False),
    DiagnosticUnavailable: (503, "ml_unavailable", "Сервис диагностики недоступен. Повторите загрузку.", True),
}


def create_app(
    adapter: DiagnosticAdapter | None = None,
    db_path: Path | None = None,
    assessor: Assessor | None = None,
    knowledge: KnowledgeStore | None = None,
) -> FastAPI:
    if adapter is None:
        adapter = NeuroDvsAdapter.from_environment() if os.environ.get("MOCK_ML_URL") else DemoAdapter()
    if db_path is None:
        db_path = Path(os.environ.get("DIGITAL_MECHANIC_DB", "data/digital-mechanic.sqlite3"))
    if knowledge is None:
        knowledge = KnowledgeStore(Path(os.environ.get("DIGITAL_MECHANIC_KNOWLEDGE_DB", "data/knowledge.sqlite3")))
    if assessor is None:
        assessor = manual_assessor(knowledge)
    store = SnapshotStore(db_path)
    workorders = WorkorderStore(db_path)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        store.initialize()
        workorders.initialize()
        knowledge.initialize()
        if isinstance(adapter, DemoAdapter) and not applicable_revisions(
            knowledge, DEMO_VEHICLE.engine_model, STATUSES
        ).revisions:
            knowledge.import_manifest(DEMO_MANIFEST)
        yield

    application = FastAPI(title="Цифровой механик", lifespan=lifespan)

    @application.exception_handler(DiagnosticError)
    async def handle_diagnostic_error(_: Request, error: DiagnosticError) -> JSONResponse:
        for kind, response in DIAGNOSTIC_ERRORS.items():
            if isinstance(error, kind):
                return error_response(*response)
        return error_response(500, "internal_error", "Внутренняя ошибка сервера диагностики.")

    @application.exception_handler(ApiError)
    async def handle_api_error(_: Request, error: ApiError) -> JSONResponse:
        return error_response(error.status, error.code, error.message, error.retryable)

    @application.exception_handler(RequestValidationError)
    async def handle_invalid_input(_: Request, __: RequestValidationError) -> JSONResponse:
        return error_response(422, "invalid_input", "Проверьте входные поля запроса.")

    application.include_router(diagnostic_router(adapter, store, assessor))
    application.include_router(question_router(adapter, store, knowledge))
    application.include_router(workorder_router(adapter, store, workorders, assessor))
    application.include_router(chat_router(adapter, store, assessor))
    return application


app = create_app()
