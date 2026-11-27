from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints, model_validator

NonBlank = Annotated[str, StringConstraints(pattern=r"\S")]
Confidence = Annotated[FiniteFloat, Field(ge=0, le=1)]
DiagnosticStatus = Literal["normal", "anomaly", "check_failed"]
RecordingQuality = Literal["pass", "fail", "unknown"]
SessionState = Literal["normal", "anomaly", "retry_recording", "review_recording"]
Disposition = Literal["answer", "clarify", "abstain"]
ClaimKind = Literal["observation", "cause", "check", "risk", "repair", "norm"]
# Утверждения этих типов выходят только со ссылкой на применимый источник.
EVIDENCE_KINDS = frozenset({"cause", "check", "risk", "repair", "norm"})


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
    # Необязательные поля: учебный адаптер их не заполняет.
    anomaly_title: NonBlank | None = None
    failure_reason: NonBlank | None = None
    checked_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def check_status_fields(self) -> Self:
        if self.status == "check_failed":
            if any(value is not None for value in (self.anomaly_code, self.anomaly_score, self.confidence)):
                raise ValueError("A failed check cannot contain anomaly metrics")
            if self.observations:
                raise ValueError("A failed check cannot contain observations")
        elif self.failure_code is not None or self.failure_reason is not None:
            raise ValueError("Only a failed check can contain a failure code or reason")
        if self.anomaly_title is not None and self.anomaly_code is None:
            raise ValueError("A fault title needs a fault code")
        if self.status == "normal" and self.anomaly_code is not None:
            raise ValueError("A normal result cannot contain an anomaly code")
        return self


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    citation_id: NonBlank
    document_id: NonBlank
    document_revision: NonBlank
    pdf_page: Annotated[int, Field(ge=1)]
    printed_page: NonBlank | None
    excerpt: NonBlank


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: ClaimKind
    text: NonBlank
    citation_ids: list[NonBlank]


class Answer(BaseModel):
    """Ответ по одному снимку диагностики: заключение или ответ на вопрос механика."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    result_id: NonBlank
    disposition: Disposition
    message: NonBlank
    claims: list[Claim]
    citations: list[Citation]

    @model_validator(mode="after")
    def check_sources(self) -> Self:
        if self.disposition != "answer" and (self.claims or self.citations):
            raise ValueError("Clarification and abstention carry no claims")
        known = {citation.citation_id for citation in self.citations}
        if len(known) != len(self.citations):
            raise ValueError("Citation IDs must be unique")
        for claim in self.claims:
            if claim.kind in EVIDENCE_KINDS and not claim.citation_ids:
                raise ValueError("A technical claim needs a source")
            if not known.issuperset(claim.citation_ids):
                raise ValueError("A claim refers to an unknown citation")
        return self


class VehicleSummary(BaseModel):
    vehicle_id: NonBlank
    engine_model: NonBlank
    label: NonBlank
    garage_no: NonBlank | None = None
    make: NonBlank | None = None
    model: NonBlank | None = None
    vehicle_type: NonBlank | None = None
    fuel: NonBlank | None = None


class SessionSummary(BaseModel):
    session_id: NonBlank
    label: NonBlank
    checked_at: AwareDatetime | None = None


# Откуда взята часть вердикта: `manual` — дословная выдержка руководства со страницей,
# `diagnostic` — результат сервиса диагностики, `none` — в руководствах сведений не найдено.
VerdictSource = Literal["manual", "diagnostic", "none"]


class VerdictPart(BaseModel):
    """Одна строка риска или рекомендации. Цитаты есть только у `source=manual`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: VerdictSource
    text: NonBlank
    citations: list[Citation] = []

    @model_validator(mode="after")
    def check_source(self) -> Self:
        if (self.source == "manual") != bool(self.citations):
            raise ValueError("Only a manual statement carries citations")
        return self


class Verdict(BaseModel):
    """Вердикт по пригодному отклонению: тип, уверенность, риск и рекомендация (F3)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    anomaly_code: NonBlank | None
    anomaly_title: NonBlank | None
    anomaly_score: FiniteFloat | None
    confidence: Confidence | None
    risk: Annotated[list[VerdictPart], Field(min_length=1)]
    recommendation: Annotated[list[VerdictPart], Field(min_length=1)]


class SessionView(BaseModel):
    diagnostic: DiagnosticResult
    state: SessionState
    # Для отклонения к сообщению о состоянии добавлены риск и рекомендация из `verdict`.
    message: str
    assessment: Answer | None = None
    can_preview: bool
    verdict: Verdict | None = None
    # Последняя ревизия предпросмотра и подтверждённая заявка по этому снимку: экран берёт их после перезагрузки.
    preview_revision: int | None = None
    defect_request_id: NonBlank | None = None
    # Номер заявки в ТОиР, если подтверждённая заявка туда передана.
    ticket_id: NonBlank | None = None
