import hashlib
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, Self

import httpx2
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StringConstraints,
    ValidationError,
    model_validator,
)

from app.diagnostics.adapter import DiagnosticNotFound, DiagnosticUnavailable, InvalidDiagnosticResult
from app.diagnostics.models import (
    AudioQuality,
    DiagnosticResult,
    DiagnosticStatus,
    NonBlank,
    SessionSummary,
    VehicleSummary,
)

FaultCode = Annotated[str, StringConstraints(pattern=r"^F(0[1-9]|1[0-4])$")]
Score = Annotated[FiniteFloat, Field(ge=0, le=1)]
SignalQuality = Literal["good", "warning", "bad"]
SIGNAL_QUALITY = {
    "good": AudioQuality(status="pass", reason_code=None),
    "warning": AudioQuality(status="pass", reason_code="NEURODVS_SIGNAL_WARNING"),
    "bad": AudioQuality(status="fail", reason_code="NEURODVS_SIGNAL_BAD"),
}
DEFAULT_TIMEOUT = 5.0
# Меняется при каждой смене сопоставления ответа ML с `DiagnosticResult`, чтобы старые снимки не совпали по `result_id`.
MAPPING_VERSION = 2


class Diagnosis(BaseModel):
    """Ответ `POST /diagnose` по разделу 5 ТЗ."""

    model_config = ConfigDict(strict=True, frozen=True)

    vehicle_id: str
    session_id: str
    status: DiagnosticStatus
    anomaly_type: FaultCode | None
    anomaly_title: str | None
    anomaly_score: Score | None
    confidence: Score | None
    signal_quality: SignalQuality
    description: str
    model_version: NonBlank

    @model_validator(mode="after")
    def check_status_fields(self) -> Self:
        if (self.status == "anomaly") != (self.anomaly_type is not None):
            raise ValueError("Only an anomaly has a fault code")
        if self.status != "anomaly" and self.anomaly_title is not None:
            raise ValueError("Only an anomaly has a fault title")
        if self.status == "check_failed" and (self.anomaly_score, self.confidence) != (None, None):
            raise ValueError("A failed check has no scores")
        return self


class CatalogSession(BaseModel):
    session_id: NonBlank
    checked_at: AwareDatetime


class CatalogVehicle(BaseModel):
    vehicle_id: NonBlank
    garage_no: str | None
    make: NonBlank
    model: str | None
    vehicle_type: str | None = None
    engine_model: NonBlank
    fuel: str | None = None
    sessions: list[CatalogSession]


class Catalog(BaseModel):
    vehicles: list[CatalogVehicle]


def vehicle_label(vehicle: CatalogVehicle) -> str:
    model = vehicle.model or ""
    name = model if model.startswith(vehicle.make) else f"{vehicle.make} {model}".strip()
    return " · ".join(part for part in (name, vehicle.garage_no, vehicle.vehicle_id) if part)


def session_label(session: CatalogSession) -> str:
    return f"{session.checked_at:%d.%m.%Y %H:%M} · {session.session_id}"


def optional_text(value: str | None) -> str | None:
    return (value.strip() or None) if value else None


def vehicle_summary(vehicle: CatalogVehicle) -> VehicleSummary:
    return VehicleSummary(
        vehicle_id=vehicle.vehicle_id,
        engine_model=vehicle.engine_model,
        label=vehicle_label(vehicle),
        garage_no=optional_text(vehicle.garage_no),
        make=vehicle.make,
        model=optional_text(vehicle.model),
        vehicle_type=optional_text(vehicle.vehicle_type),
        fuel=optional_text(vehicle.fuel),
    )


def normalize(diagnosis: Diagnosis, engine_model: str, checked_at: datetime | None) -> DiagnosticResult:
    """`result_id` зависит от ответа сервиса, карточки проверки и версии сопоставления.

    Описание от ML остаётся недоверенным текстом: при отклонении это наблюдение, при сбое записи причина
    отбраковки. В сообщения сервера оно не попадает.
    """
    canonical = json.dumps(
        {
            "checked_at": checked_at.isoformat() if checked_at else None,
            "engine_model": engine_model,
            "mapping": MAPPING_VERSION,
            "response": diagnosis.model_dump(mode="json"),
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    digest = hashlib.sha256(canonical.encode()).hexdigest()[:16]
    failed = diagnosis.status == "check_failed"
    anomaly = diagnosis.status == "anomaly"
    return DiagnosticResult(
        schema_version="1.0-draft",
        source="neurodvs",
        result_id=f"neurodvs:{diagnosis.vehicle_id}:{diagnosis.session_id}:{digest}",
        session_id=diagnosis.session_id,
        vehicle_id=diagnosis.vehicle_id,
        engine_model=engine_model,
        status=diagnosis.status,
        model_version=diagnosis.model_version,
        anomaly_code=diagnosis.anomaly_type,
        anomaly_score=diagnosis.anomaly_score,
        confidence=diagnosis.confidence,
        audio_quality=SIGNAL_QUALITY["bad" if failed else diagnosis.signal_quality],
        observations=[diagnosis.description] if anomaly and diagnosis.description.strip() else [],
        failure_code="NEURODVS_CHECK_FAILED" if failed else None,
        anomaly_title=optional_text(diagnosis.anomaly_title),
        failure_reason=optional_text(diagnosis.description) if failed else None,
        checked_at=checked_at,
    )


class NeuroDvsAdapter:
    """Машины и сессии из `vehicles.json`, результат из `POST {url}/diagnose` Mock ML НейроДВС."""

    def __init__(
        self,
        url: str,
        vehicles_path: Path,
        timeout: float = DEFAULT_TIMEOUT,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        catalog = Catalog.model_validate_json(vehicles_path.read_bytes())
        self._vehicles = {vehicle.vehicle_id: vehicle for vehicle in catalog.vehicles}
        self._client = httpx2.Client(base_url=url, timeout=timeout, transport=transport)

    @classmethod
    def from_environment(cls) -> Self:
        path = os.environ.get("NEURODVS_VEHICLES_PATH")
        if not path:
            raise RuntimeError("Для MOCK_ML_URL задайте путь к vehicles.json в NEURODVS_VEHICLES_PATH.")
        timeout = float(os.environ.get("MOCK_ML_TIMEOUT") or DEFAULT_TIMEOUT)
        return cls(os.environ["MOCK_ML_URL"], Path(path), timeout)

    def list_vehicles(self) -> list[VehicleSummary]:
        return [vehicle_summary(vehicle) for vehicle in self._vehicles.values()]

    def list_sessions(self, vehicle_id: str) -> list[SessionSummary]:
        if vehicle_id not in self._vehicles:
            raise DiagnosticNotFound
        return [
            SessionSummary(session_id=session.session_id, label=session_label(session), checked_at=session.checked_at)
            for session in self._vehicles[vehicle_id].sessions
        ]

    def get_result(self, vehicle_id: str, session_id: str) -> DiagnosticResult:
        vehicle = self._vehicles.get(vehicle_id)
        session = next((item for item in vehicle.sessions if item.session_id == session_id), None) if vehicle else None
        if vehicle is None or session is None:
            raise DiagnosticNotFound
        try:
            response = self._client.post("/diagnose", json={"vehicle_id": vehicle_id, "session_id": session_id})
        except httpx2.HTTPError as error:
            raise DiagnosticUnavailable from error
        if response.status_code == 404:
            raise DiagnosticNotFound
        if response.status_code >= 500:
            raise DiagnosticUnavailable
        if response.status_code != 200:
            raise InvalidDiagnosticResult(f"Unexpected status {response.status_code}")
        try:
            diagnosis = Diagnosis.model_validate_json(response.content)
            if (diagnosis.vehicle_id, diagnosis.session_id) != (vehicle_id, session_id):
                raise InvalidDiagnosticResult("Result belongs to another session")
            return normalize(diagnosis, vehicle.engine_model, session.checked_at)
        except ValidationError as error:
            raise InvalidDiagnosticResult from error
