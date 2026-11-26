from fastapi import APIRouter
from pydantic import BaseModel

from app.api.session_context import load_current
from app.diagnostics.adapter import DiagnosticAdapter
from app.diagnostics.assessment import Assessor
from app.diagnostics.models import SessionSummary, SessionView, VehicleSummary
from app.diagnostics.presentation import present_result, session_state
from app.storage.snapshots import SnapshotStore


class VehicleList(BaseModel):
    items: list[VehicleSummary]


class SessionList(BaseModel):
    items: list[SessionSummary]


def diagnostic_router(adapter: DiagnosticAdapter, store: SnapshotStore, assessor: Assessor) -> APIRouter:
    router = APIRouter(prefix="/api/vehicles", tags=["Диагностика"])

    @router.get("")
    def list_vehicles() -> VehicleList:
        return VehicleList(items=adapter.list_vehicles())

    @router.get("/{vehicle_id}/sessions")
    def list_sessions(vehicle_id: str) -> SessionList:
        return SessionList(items=adapter.list_sessions(vehicle_id))

    @router.get("/{vehicle_id}/sessions/{session_id}")
    def get_session(vehicle_id: str, session_id: str) -> SessionView:
        result = load_current(adapter, store, vehicle_id, session_id)
        assessment = assessor(result) if session_state(result) == "anomaly" else None
        return present_result(result, assessment)

    return router
