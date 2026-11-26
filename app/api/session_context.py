from pydantic import ValidationError

from app.api.errors import stale_result
from app.diagnostics.adapter import DiagnosticAdapter, InvalidDiagnosticResult
from app.diagnostics.models import DiagnosticResult
from app.storage.snapshots import SnapshotStore


def load_current(
    adapter: DiagnosticAdapter, store: SnapshotStore, vehicle_id: str, session_id: str
) -> DiagnosticResult:
    """Текущий снимок сессии после проверки принадлежности и схемы."""
    raw = adapter.get_result(vehicle_id, session_id)
    try:
        result = DiagnosticResult.model_validate(raw)
    except ValidationError as error:
        raise InvalidDiagnosticResult from error
    if result.vehicle_id != vehicle_id or result.session_id != session_id:
        raise InvalidDiagnosticResult
    return store.remember(result)


def require_current(
    adapter: DiagnosticAdapter, store: SnapshotStore, vehicle_id: str, session_id: str, result_id: str
) -> DiagnosticResult:
    """Текущий снимок, если запрос относится к нему. Иначе `409 stale_result`."""
    result = load_current(adapter, store, vehicle_id, session_id)
    if result.result_id != result_id:
        raise stale_result()
    return result
