import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic_ai.models import Model

from app.agent.chat import ChatAgent
from app.agent.settings import llm_from_env, timeout_from_env
from app.agent.usage import UsageStore
from app.agent.workorders import StoredPreviews
from app.api.chat import chat_router
from app.api.diagnostics import diagnostic_router
from app.api.errors import ApiError, error_response
from app.api.fleet import fleet_router
from app.api.health import health_router
from app.api.manuals import ManualNotFound, ManualUnavailable, manual_router
from app.api.quality import quality_router
from app.api.questions import manual_answerer, question_router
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
from app.diagnostics.history import CheckHistory, PastRequest
from app.diagnostics.neurodvs import NeuroDvsAdapter
from app.diagnostics.screening import ScreenedAdapter
from app.knowledge.registry import STATUSES, KnowledgeStore
from app.knowledge.search import applicable_revisions
from app.storage.snapshots import SnapshotStore
from app.storage.workorders import WorkorderStore
from app.workorders.context import current_actor
from app.workorders.toir import ToirClient


WEB_ROOT = Path(__file__).resolve().parent / "web"
DEMO_MANIFEST = Path(__file__).resolve().parent / "knowledge" / "demo" / "manifest.json"
DEMO_CARDS = DEMO_MANIFEST.with_name("cards.json")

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
    manuals_manifest: Path | None = None,
    toir: ToirClient | None = None,
    cards_path: Path | None = None,
    llm: Model | None = None,
) -> FastAPI:
    """`llm` подменяет модель агента в тестах. Без него модель берётся из окружения."""
    if adapter is None:
        adapter = NeuroDvsAdapter.from_environment() if os.environ.get("MOCK_ML_URL") else DemoAdapter()
    demo = isinstance(adapter, DemoAdapter)
    # Проба готовности различает режим по исходному адаптеру, до обёртки отсева.
    source = adapter
    adapter = ScreenedAdapter(adapter)
    if db_path is None:
        db_path = Path(os.environ.get("DIGITAL_MECHANIC_DB", "data/digital-mechanic.sqlite3"))
    if knowledge is None:
        knowledge = KnowledgeStore(
            Path(os.environ.get("DIGITAL_MECHANIC_KNOWLEDGE_DB", db_path.parent / "knowledge.sqlite3"))
        )
    if manuals_manifest is None and "DIGITAL_MECHANIC_MANUALS" in os.environ:
        manuals_manifest = Path(os.environ["DIGITAL_MECHANIC_MANUALS"])
    if assessor is None:
        assessor = manual_assessor(knowledge)
    # Карточки проверенных фактов для ответов на вопросы. Для учебного адаптера берутся учебные карточки,
    # для своих руководств путь задаётся явно. Без карточек отвечает прежний ответчик.
    if cards_path is None and os.environ.get("DIGITAL_MECHANIC_CARDS"):
        cards_path = Path(os.environ["DIGITAL_MECHANIC_CARDS"])
    if cards_path is None and demo:
        cards_path = DEMO_CARDS
    if toir is None and os.environ.get("MOCK_TOIR_URL"):
        toir = ToirClient(timeout=float(os.environ.get("MOCK_TOIR_TIMEOUT") or 10))
    store = SnapshotStore(db_path)
    workorders = WorkorderStore(db_path)
    usage = UsageStore(db_path)
    history = CheckHistory(adapter)

    def past_requests(vehicle_id: str) -> list[PastRequest]:
        """Подтверждённые заявки машины для истории: из того же хранилища, что у `POST defect-requests`."""
        return [
            PastRequest(
                request_id=request.request_id,
                session_id=request.session_id,
                confirmed_at=request.confirmation.confirmed_at,
                summary=request.summary,
            )
            for request in workorders.vehicle_requests(current_actor(), vehicle_id)
        ]

    agent = ChatAgent(
        adapter,
        store,
        assessor,
        knowledge,
        StoredPreviews(workorders, assessor, knowledge, toir is not None),
        usage,
        llm or llm_from_env(),
        timeout_from_env(),
        manual_answerer(cards_path),
        history=history,
        requests_source=past_requests,
        cards_path=cards_path,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        store.initialize()
        workorders.initialize()
        usage.initialize()
        knowledge.initialize()
        if manuals_manifest is not None:
            knowledge.import_manifest(manuals_manifest)
        elif demo and not applicable_revisions(knowledge, DEMO_VEHICLE.engine_model, STATUSES).revisions:
            knowledge.import_manifest(DEMO_MANIFEST)
        yield
        if toir is not None:
            toir.close()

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

    @application.exception_handler(ManualNotFound)
    async def handle_manual_not_found(_: Request, __: ManualNotFound) -> JSONResponse:
        return error_response(404, "not_found", "Редакция или страница руководства не найдена.")

    @application.exception_handler(ManualUnavailable)
    async def handle_manual_unavailable(_: Request, __: ManualUnavailable) -> JSONResponse:
        return error_response(410, "manual_unavailable", "Файл руководства недоступен или не совпадает с реестром.")

    application.include_router(diagnostic_router(adapter, store, assessor, workorders))
    application.include_router(question_router(adapter, store, knowledge, cards_path=cards_path))
    application.include_router(workorder_router(adapter, store, workorders, assessor, knowledge, toir))
    application.include_router(chat_router(agent))
    application.include_router(manual_router(knowledge, cards_path))
    application.include_router(fleet_router(adapter, past_requests))
    application.include_router(health_router(source, store, knowledge))
    application.include_router(quality_router(knowledge, manual_answerer(cards_path), cards_path is not None))

    @application.api_route(
        "/api/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
        include_in_schema=False,
    )
    async def unknown_api_path(path: str) -> None:
        """Неизвестный путь API отвечает общим конвертом ошибки, а не ответом раздачи статики."""
        raise ApiError(404, "not_found", "Такого пути API нет.")

    application.mount("/", StaticFiles(directory=WEB_ROOT, html=True), name="web")
    return application


app = create_app()
