from typing import Protocol

from app.diagnostics.models import (
    AudioQuality,
    DiagnosticResult,
    DiagnosticStatus,
    RecordingQuality,
    SessionSummary,
    VehicleSummary,
)


class DiagnosticError(Exception):
    pass


class DiagnosticNotFound(DiagnosticError):
    pass


class DiagnosticUnavailable(DiagnosticError):
    pass


class InvalidDiagnosticResult(DiagnosticError):
    pass


class DiagnosticAdapter(Protocol):
    def list_vehicles(self) -> list[VehicleSummary]: ...

    def list_sessions(self, vehicle_id: str) -> list[SessionSummary]: ...

    def get_result(self, vehicle_id: str, session_id: str) -> object: ...


DEMO_VEHICLE = VehicleSummary(
    vehicle_id="demo-vehicle-01", engine_model="УЧ-ДВС-А", label="Учебная машина 01"
)
DEMO_SCORES = {"normal": (0.07, 0.82), "anomaly": (0.73, 0.61), "check_failed": (None, None)}


def demo_result(
    number: int,
    status: DiagnosticStatus,
    quality: RecordingQuality = "pass",
    reason_code: str | None = None,
) -> DiagnosticResult:
    anomaly = status == "anomaly"
    failed = status == "check_failed"
    anomaly_score, confidence = DEMO_SCORES[status]
    return DiagnosticResult(
        schema_version="1.0-draft",
        source="demo",
        result_id=f"demo-result-{number:03d}",
        session_id=f"demo-session-{number:03d}",
        vehicle_id=DEMO_VEHICLE.vehicle_id,
        engine_model=DEMO_VEHICLE.engine_model,
        status=status,
        model_version="demo-1",
        anomaly_code="DEMO_UNCLASSIFIED_SOUND" if anomaly else None,
        anomaly_score=anomaly_score,
        confidence=confidence,
        audio_quality=AudioQuality(status=quality, reason_code=reason_code),
        observations=["Вымышленный сигнал содержит повторяющийся звуковой признак."] if anomaly else [],
        failure_code="DEMO_AUDIO_QUALITY" if failed else None,
    )


class DemoAdapter:
    def __init__(self) -> None:
        samples = (
            ("Норма", demo_result(1, "normal")),
            ("Отклонение", demo_result(2, "anomaly")),
            ("Сбой проверки", demo_result(3, "check_failed", "fail", "DEMO_BACKGROUND_NOISE")),
            ("Непригодная запись", demo_result(4, "anomaly", "fail", "DEMO_BACKGROUND_NOISE")),
            ("Качество неизвестно", demo_result(5, "anomaly", "unknown")),
        )
        self._sessions = {
            result.session_id: (SessionSummary(session_id=result.session_id, label=label), result)
            for label, result in samples
        }

    def list_vehicles(self) -> list[VehicleSummary]:
        return [DEMO_VEHICLE]

    def list_sessions(self, vehicle_id: str) -> list[SessionSummary]:
        if vehicle_id != DEMO_VEHICLE.vehicle_id:
            raise DiagnosticNotFound
        return [session for session, _ in self._sessions.values()]

    def get_result(self, vehicle_id: str, session_id: str) -> DiagnosticResult:
        if vehicle_id != DEMO_VEHICLE.vehicle_id or session_id not in self._sessions:
            raise DiagnosticNotFound
        return self._sessions[session_id][1]
