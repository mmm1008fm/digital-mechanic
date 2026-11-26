from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, model_validator

NonBlank = Annotated[str, StringConstraints(pattern=r"\S")]
Confidence = Annotated[FiniteFloat, Field(ge=0, le=1)]
DiagnosticStatus = Literal["normal", "anomaly", "check_failed"]
RecordingQuality = Literal["pass", "fail", "unknown"]
SessionState = Literal["normal", "anomaly", "retry_recording", "review_recording"]


class AudioQuality(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, revalidate_instances="always")

    status: RecordingQuality
    reason_code: NonBlank | None


class DiagnosticResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, revalidate_instances="always")

    schema_version: Literal["1.0-draft"]
    source: Literal["demo", "neurodvs"]
    result_id: NonBlank
    session_id: NonBlank
    vehicle_id: NonBlank
    engine_model: NonBlank
    status: DiagnosticStatus
    model_version: NonBlank
    anomaly_code: NonBlank | None
    anomaly_score: FiniteFloat | None
    confidence: Confidence | None
    audio_quality: AudioQuality
    observations: list[NonBlank]
    failure_code: NonBlank | None

    @model_validator(mode="after")
    def check_status_fields(self) -> Self:
        if self.status == "check_failed":
            if any(value is not None for value in (self.anomaly_code, self.anomaly_score, self.confidence)):
                raise ValueError("A failed check cannot contain anomaly metrics")
            if self.observations:
                raise ValueError("A failed check cannot contain observations")
        elif self.failure_code is not None:
            raise ValueError("Only a failed check can contain a failure code")
        if self.status == "normal" and self.anomaly_code is not None:
            raise ValueError("A normal result cannot contain an anomaly code")
        return self


class VehicleSummary(BaseModel):
    vehicle_id: NonBlank
    engine_model: NonBlank
    label: NonBlank


class SessionSummary(BaseModel):
    session_id: NonBlank
    label: NonBlank


class SessionView(BaseModel):
    diagnostic: DiagnosticResult
    state: SessionState
    message: str
    assessment: None = None
    can_preview: bool
