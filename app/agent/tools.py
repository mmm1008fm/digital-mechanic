"""Инструменты агента: диагностика, поиск по руководствам, предпросмотр заявки.

Машину, сессию и модель двигателя задаёт сервер через `Session`. Модель не может
выбрать другую машину или другой двигатель. Подтверждение и отправка заявки в ТОиР
в инструменты не входят: это отдельное действие механика.
"""

from dataclasses import dataclass, field
from typing import Literal, Protocol

from pydantic import BaseModel
from pydantic_ai import RunContext

from app.api.errors import stale_result
from app.api.session_context import load_current
from app.diagnostics.adapter import DiagnosticAdapter
from app.diagnostics.assessment import Assessor
from app.diagnostics.models import Citation, DiagnosticResult, SessionView
from app.diagnostics.presentation import present_result, session_state
from app.knowledge.registry import KnowledgeStore
from app.knowledge.search import search
from app.storage.snapshots import SnapshotStore

ToolName = Literal["diagnostics", "search_manuals", "prepare_defect_preview"]
TITLES: dict[ToolName, str] = {
    "diagnostics": "Диагностика",
    "search_manuals": "Поиск по руководствам",
    "prepare_defect_preview": "Предпросмотр заявки",
}
SEARCH_LIMIT = 5
NO_KNOWLEDGE = "База руководств не подключена."
NO_WORKORDERS = "Заявки недоступны: сервис заявок не подключён."
NOT_ANOMALY = "Заявку можно готовить только по пригодной записи с отклонением."
NOT_SENT = "Это предпросмотр. Заявка не отправлена: её подтверждает и отправляет механик."


class WorkorderPreviewer(Protocol):
    """Сервис заявок. Готовит предпросмотр дефектовки и ничего не отправляет в ТОиР."""

    def preview(self, result: DiagnosticResult, comment: str | None) -> BaseModel: ...


class ToolUse(BaseModel):
    name: ToolName
    title: str
    detail: str | None = None
    preview: dict | None = None


@dataclass
class Session:
    adapter: DiagnosticAdapter
    store: SnapshotStore
    assessor: Assessor
    knowledge: KnowledgeStore | None
    workorders: WorkorderPreviewer | None
    result: DiagnosticResult
    view: SessionView | None = None
    found: dict[str, Citation] = field(default_factory=dict)
    preview: dict | None = None
    tools: list[ToolUse] = field(default_factory=list)

    def used(self, name: ToolName, detail: str | None = None, preview: dict | None = None) -> None:
        self.tools.append(ToolUse(name=name, title=TITLES[name], detail=detail, preview=preview))


def diagnostics(ctx: RunContext[Session]) -> dict:
    """Текущий результат акустической диагностики этой сессии: состояние, качество записи,
    наблюдения модели и заключение. Вызывай на вопросы о результате проверки двигателя."""
    session = ctx.deps
    current = session.result
    result = load_current(session.adapter, session.store, current.vehicle_id, current.session_id)
    if result.result_id != current.result_id:
        raise stale_result()
    usable = session_state(result) == "anomaly"
    session.view = present_result(result, session.assessor(result) if usable else None)
    session.used("diagnostics", session.view.state)
    return session.view.model_dump(mode="json")


def search_manuals(ctx: RunContext[Session], query: str) -> dict:
    """Поиск по руководствам на двигатель этой машины: нормативы, процедуры, проверки, ремонт.
    Возвращает фрагменты с evidence_id, документом, редакцией и страницей. Ссылаться можно
    только на evidence_id из этой выдачи."""
    session = ctx.deps
    session.used("search_manuals", query)
    if session.knowledge is None:
        return {"status": "unavailable", "message": NO_KNOWLEDGE, "fragments": []}
    hits = search(session.knowledge, session.result.engine_model, query, limit=SEARCH_LIMIT)
    for hit in hits:
        session.found[hit.evidence_id] = Citation(
            citation_id=hit.evidence_id,
            document_id=hit.document_id,
            document_revision=hit.revision,
            pdf_page=hit.pdf_page,
            printed_page=hit.printed_page,
            excerpt=hit.excerpt,
        )
    return {
        "status": "ok" if hits else "empty",
        "engine_model": session.result.engine_model,
        "fragments": [
            {
                "evidence_id": hit.evidence_id,
                "document_id": hit.document_id,
                "revision": hit.revision,
                "pdf_page": hit.pdf_page,
                "printed_page": hit.printed_page,
                "section": hit.section,
                "excerpt": hit.excerpt,
            }
            for hit in hits
        ],
    }


def prepare_defect_preview(ctx: RunContext[Session], comment: str | None = None) -> dict:
    """Подготовить предпросмотр заявки на дефектовку по текущему отклонению. Заявку не отправляет
    и не подтверждает: это делает механик отдельной кнопкой."""
    session = ctx.deps
    if session.workorders is None:
        session.used("prepare_defect_preview", NO_WORKORDERS)
        return {"status": "unavailable", "message": NO_WORKORDERS}
    if session_state(session.result) != "anomaly":
        session.used("prepare_defect_preview", NOT_ANOMALY)
        return {"status": "not_allowed", "message": NOT_ANOMALY}
    session.preview = session.workorders.preview(session.result, comment or None).model_dump(mode="json")
    session.used("prepare_defect_preview", NOT_SENT, session.preview)
    return {"status": "preview", "message": NOT_SENT, "preview": session.preview}


TOOLS = (diagnostics, search_manuals, prepare_defect_preview)
