from fastapi import APIRouter

from app.api.errors import request_not_allowed
from app.api.session_context import require_current
from app.diagnostics.adapter import DiagnosticAdapter
from app.diagnostics.assessment import Assessor
from app.diagnostics.presentation import session_state
from app.storage.snapshots import SnapshotStore
from app.storage.workorders import WorkorderStore
from app.workorders.draft import build_draft
from app.workorders.models import Preview, PreviewInput

NOT_ANOMALY = "Заявку можно готовить только по пригодной записи с отклонением."


def workorder_router(
    adapter: DiagnosticAdapter, store: SnapshotStore, workorders: WorkorderStore, assessor: Assessor
) -> APIRouter:
    router = APIRouter(tags=["Дефектовка"])

    @router.put("/api/vehicles/{vehicle_id}/sessions/{session_id}/defect-preview")
    def put_preview(vehicle_id: str, session_id: str, body: PreviewInput) -> Preview:
        result = require_current(adapter, store, vehicle_id, session_id, body.result_id)
        if session_state(result) != "anomaly":
            raise request_not_allowed(NOT_ANOMALY)
        draft = build_draft(result, assessor(result), body.comment, body.priority)
        return workorders.save_preview(result.result_id, body.expected_preview_revision, body.comment, draft)

    return router
