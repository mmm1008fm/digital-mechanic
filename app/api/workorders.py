from typing import Annotated

from fastapi import APIRouter, Depends, Response

from app.api.session_context import load_current, require_current
from app.diagnostics.adapter import DiagnosticAdapter
from app.diagnostics.assessment import Assessor
from app.diagnostics.presentation import session_state
from app.storage.snapshots import SnapshotStore
from app.storage.workorders import WorkorderStore
from app.workorders.context import Actor, current_actor
from app.workorders.draft import build_draft
from app.workorders.errors import not_anomaly, request_not_found
from app.workorders.models import ConfirmInput, DefectRequest, DefectRequestView, Preview, PreviewInput

CurrentActor = Annotated[Actor, Depends(current_actor)]
SESSION = "/api/vehicles/{vehicle_id}/sessions/{session_id}"


def request_view(payload: DefectRequest) -> DefectRequestView:
    return DefectRequestView(request_id=payload.request_id, delivery_status="local", payload=payload)


def workorder_router(
    adapter: DiagnosticAdapter, store: SnapshotStore, workorders: WorkorderStore, assessor: Assessor
) -> APIRouter:
    router = APIRouter(tags=["Дефектовка"])

    @router.put(f"{SESSION}/defect-preview")
    def put_preview(vehicle_id: str, session_id: str, body: PreviewInput) -> Preview:
        result = require_current(adapter, store, vehicle_id, session_id, body.result_id)
        if session_state(result) != "anomaly":
            raise not_anomaly()
        draft = build_draft(result, assessor(result), body.comment, body.priority)
        return workorders.save_preview(result.result_id, body.expected_preview_revision, body.comment, draft)

    @router.post(f"{SESSION}/defect-requests", status_code=201)
    def confirm_request(
        vehicle_id: str, session_id: str, body: ConfirmInput, actor: CurrentActor, response: Response
    ) -> DefectRequestView:
        current = load_current(adapter, store, vehicle_id, session_id)
        payload, created = workorders.confirm(actor, current, body.result_id, body.preview_revision)
        if not created:
            response.status_code = 200
        return request_view(payload)

    @router.get("/api/defect-requests/{request_id}")
    def get_request(request_id: str, actor: CurrentActor) -> DefectRequestView:
        payload = workorders.get_request(actor, request_id)
        if payload is None:
            raise request_not_found()
        return request_view(payload)

    return router
