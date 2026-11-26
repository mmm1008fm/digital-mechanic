from fastapi import APIRouter
from pydantic import BaseModel, ValidationError

from app.diagnostics.adapter import DiagnosticAdapter, InvalidDiagnosticResult
from app.diagnostics.models import DiagnosticResult, SessionSummary, SessionView, VehicleSummary
from app.diagnostics.presentation import present_result
from app.storage.snapshots import SnapshotStore


class VehicleList(BaseModel):
    items: list[VehicleSummary]


class SessionList(BaseModel):
    items: list[SessionSummary]


def diagnostic_router(adapter: DiagnosticAdapter, store: SnapshotStore) -> APIRouter:
    router = APIRouter(prefix="/api/vehicles", tags=["Диагностика"])

    @router.get("")
    def list_vehicles() -> VehicleList:
        return VehicleList(items=adapter.list_vehicles())

    @router.get("/{vehicle_id}/sessions")
    def list_sessions(vehicle_id: str) -> SessionList:
        return SessionList(items=adapter.list_sessions(vehicle_id))

    @router.get("/{vehicle_id}/sessions/{session_id}")
    def get_session(vehicle_id: str, session_id: str) -> SessionView:
        raw = adapter.get_result(vehicle_id, session_id)
        try:
            result = DiagnosticResult.model_validate(raw)
        except ValidationError as error:
            raise InvalidDiagnosticResult from error
        if result.vehicle_id != vehicle_id or result.session_id != session_id:
            raise InvalidDiagnosticResult
        return present_result(store.remember(result))

    return router
