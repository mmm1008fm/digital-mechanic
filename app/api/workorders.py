from typing import Annotated

from fastapi import APIRouter, Depends, Response

from app.api.session_context import load_current, require_current
from app.diagnostics.adapter import DiagnosticAdapter
from app.diagnostics.assessment import Assessor
from app.diagnostics.presentation import session_state
from app.knowledge.registry import KnowledgeStore
from app.storage.snapshots import SnapshotStore
from app.storage.workorders import WorkorderStore
from app.workorders.context import Actor, current_actor
from app.workorders.delivery import outcome_fields, request_view, rule, ticket_for
from app.workorders.draft import build_draft, engine_manuals
from app.workorders.errors import not_anomaly, request_not_found
from app.workorders.models import (
    ConfirmInput,
    DefectRequest,
    DefectRequestView,
    Delivery,
    Preview,
    PreviewInput,
    RetryInput,
)
from app.workorders.toir import NotTransferable, Outcome, Ticket, ToirClient, Uncertain

CurrentActor = Annotated[Actor, Depends(current_actor)]
SESSION = "/api/vehicles/{vehicle_id}/sessions/{session_id}"


def workorder_router(
    adapter: DiagnosticAdapter,
    store: SnapshotStore,
    workorders: WorkorderStore,
    assessor: Assessor,
    knowledge: KnowledgeStore,
    toir: ToirClient | None,
) -> APIRouter:
    router = APIRouter(tags=["Дефектовка"])

    def prepare_ticket(payload: DefectRequest) -> Ticket:
        return ticket_for(payload, store.get(payload.result_id), knowledge, assessor)

    def transfer(payload: DefectRequest, attempt: int, ticket: Ticket | None = None) -> Delivery:
        """Одна занятая попытка передачи. Идёт после фиксации заявки, вне транзакции SQLite."""
        try:
            ticket = ticket or prepare_ticket(payload)
        except NotTransferable as error:
            return workorders.record_delivery(payload.request_id, attempt, "local", None, error.reason)
        outcome: Outcome = Uncertain(reason="сбой при отправке")
        try:
            outcome = toir.submit(ticket)
        finally:
            delivery = workorders.record_delivery(payload.request_id, attempt, *outcome_fields(outcome))
        return delivery

    def view(payload: DefectRequest, delivery: Delivery) -> DefectRequestView:
        if toir is not None and rule(delivery, True).retry != "none":
            try:
                prepare_ticket(payload)
            except NotTransferable as error:
                return request_view(payload, delivery, True, error.reason)
        return request_view(payload, delivery, toir is not None)

    @router.put(f"{SESSION}/defect-preview")
    def put_preview(vehicle_id: str, session_id: str, body: PreviewInput) -> Preview:
        result = require_current(adapter, store, vehicle_id, session_id, body.result_id)
        if session_state(result) != "anomaly":
            raise not_anomaly()
        draft = build_draft(
            result, assessor(result), body.comment, body.priority, engine_manuals(knowledge, result.engine_model)
        )
        return workorders.save_preview(result.result_id, body.expected_preview_revision, body.comment, draft)

    @router.post(f"{SESSION}/defect-requests", status_code=201)
    def confirm_request(
        vehicle_id: str, session_id: str, body: ConfirmInput, actor: CurrentActor, response: Response
    ) -> DefectRequestView:
        current = load_current(adapter, store, vehicle_id, session_id)
        payload, delivery, created = workorders.confirm(
            actor, current, body.result_id, body.preview_revision, transfer=toir is not None
        )
        if not created:
            response.status_code = 200
        elif toir is not None:
            delivery = transfer(payload, delivery.attempt)
        return view(payload, delivery)

    @router.get("/api/defect-requests/{request_id}")
    def get_request(request_id: str, actor: CurrentActor) -> DefectRequestView:
        found = workorders.get_request(actor, request_id)
        if found is None:
            raise request_not_found()
        return view(*found)

    @router.post("/api/defect-requests/{request_id}/delivery")
    def retry_delivery(request_id: str, actor: CurrentActor, body: RetryInput | None = None) -> DefectRequestView:
        """Повторная передача по явному действию механика. Правила — в `app/workorders/delivery.py`."""
        if toir is None:
            return get_request(request_id, actor)
        existing = workorders.get_request(actor, request_id)
        if existing is None:
            raise request_not_found()
        payload, delivery = existing
        if rule(delivery, True).retry == "none":
            return view(payload, delivery)
        try:
            ticket = prepare_ticket(payload)
        except NotTransferable as error:
            return request_view(payload, delivery, True, error.reason)
        found = workorders.claim_delivery(actor, request_id, bool(body and body.confirm_duplicate_risk))
        if found is None:
            raise request_not_found()
        payload, delivery, claimed = found
        return view(payload, transfer(payload, delivery.attempt, ticket) if claimed else delivery)

    return router
