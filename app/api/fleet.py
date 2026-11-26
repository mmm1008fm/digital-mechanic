from fastapi import APIRouter

from app.diagnostics.adapter import DiagnosticAdapter
from app.diagnostics.fleet import FleetSummary, fleet_summary
from app.diagnostics.history import CheckHistory, RequestSource, VehicleHistory, vehicle_history


def fleet_router(adapter: DiagnosticAdapter, requests: RequestSource | None = None) -> APIRouter:
    """`requests` отдаёт заявки машины. Без него история содержит только проверки."""
    history = CheckHistory(adapter)
    router = APIRouter(prefix="/api", tags=["Парк"])

    @router.get("/vehicles/{vehicle_id}/history")
    def get_history(vehicle_id: str) -> VehicleHistory:
        return vehicle_history(history, vehicle_id, requests)

    @router.get("/fleet/summary")
    def get_summary() -> FleetSummary:
        return fleet_summary(history)

    return router
