import sqlite3
from contextlib import closing

from app.diagnostics.assessment import Assessor
from app.diagnostics.models import DiagnosticResult
from app.knowledge.registry import KnowledgeStore
from app.storage.workorders import WorkorderStore, latest_revision
from app.workorders.context import Actor
from app.workorders.delivery import request_view
from app.workorders.draft import build_draft, engine_manuals
from app.workorders.models import Preview


class StoredPreviews:
    """Предпросмотр для агента: новая ревизия в том же хранилище и по тем же правилам,
    что у `PUT defect-preview`. Подтверждения и отправки в ТОиР здесь нет."""

    def __init__(
        self,
        store: WorkorderStore,
        assessor: Assessor,
        knowledge: KnowledgeStore | None = None,
        toir_configured: bool = False,
    ) -> None:
        self.store = store
        self.assessor = assessor
        self.knowledge = knowledge
        self.toir_configured = toir_configured

    def confirmed(self, actor: Actor, result: DiagnosticResult) -> str | None:
        with closing(sqlite3.connect(self.store.path)) as database:
            row = database.execute(
                "SELECT request_id FROM defect_requests WHERE fleet_id = ? AND result_id = ?",
                (actor.fleet_id, result.result_id),
            ).fetchone()
        return None if row is None else row[0]

    def delivery(self, actor: Actor, result: DiagnosticResult) -> tuple[str | None, str] | None:
        """Номер заявки в ТОиР и сообщение о передаче — те же, что в ответе `GET /api/defect-requests/{id}`."""
        found = self.store.find_request(actor, result.result_id)
        if found is None:
            return None
        view = request_view(*found, self.toir_configured)
        return view.ticket_id, view.delivery_message

    def preview(self, result: DiagnosticResult, comment: str | None) -> Preview:
        """Гонка с другой правкой или подтверждением даёт `409 stale_preview` или `409 already_confirmed`."""
        manuals = [] if self.knowledge is None else engine_manuals(self.knowledge, result.engine_model)
        draft = build_draft(result, self.assessor(result), comment, None, manuals)
        with closing(sqlite3.connect(self.store.path)) as database:
            current = latest_revision(database, result.result_id)
        return self.store.save_preview(result.result_id, current, comment, draft)
