from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.diagnostics.models import Citation, NonBlank

Priority = Literal["routine", "priority_review", "manual_assessment"]
DeliveryStatus = Literal["local", "queued", "delivered", "failed", "pending_reconciliation"]
DeliveryRetry = Literal["none", "allowed", "confirm_duplicate_risk"]
Revision = Annotated[int, Field(ge=1)]
Comment = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def require_manual_without_checks(priority: Priority, checks: list["Check"]) -> None:
    if not any(check.citations for check in checks) and priority != "manual_assessment":
        raise ValueError("A request without sourced checks needs manual assessment")


class ManualRef(BaseModel):
    """Руководство на двигатель целиком: документ и редакция без страницы и цитаты."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: NonBlank
    document_revision: NonBlank


class Check(BaseModel):
    """Работа заявки. Пустой `citations` — ручная дефектовка: ссылки на раздел руководства нет.

    `manuals` заполняется только у ручной дефектовки: утверждённые руководства на двигатель,
    которые заявка ТОиР называет целиком, потому что раздела по отклонению в них не найдено.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    instruction: NonBlank
    citations: list[Citation]
    manuals: list[ManualRef] = []

    @model_validator(mode="after")
    def check_unique_citations(self) -> Self:
        if len(set(self.citations)) != len(self.citations):
            raise ValueError("Citations of a check must be unique")
        if self.citations and self.manuals:
            raise ValueError("A sourced check does not name whole manuals")
        return self


class Draft(BaseModel):
    """Поля будущей заявки по схеме `defect-request.schema.json`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    summary: NonBlank
    priority: Priority
    checks: list[Check]

    @model_validator(mode="after")
    def check_priority(self) -> Self:
        require_manual_without_checks(self.priority, self.checks)
        return self


class PreviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    result_id: NonBlank
    expected_preview_revision: Revision | None
    comment: Comment | None = None
    priority: Priority | None = None


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    result_id: NonBlank
    preview_revision: Revision
    draft: Draft


class ConfirmInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    result_id: NonBlank
    preview_revision: Revision


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    actor_id: NonBlank
    confirmed_at: AwareDatetime
    preview_revision: Revision


class DefectRequest(BaseModel):
    """Подтверждённая заявка по схеме `defect-request.schema.json`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal["1.0-draft"]
    kind: Literal["defect_inspection"]
    request_id: NonBlank
    source: Literal["demo", "neurodvs"]
    vehicle_id: NonBlank
    session_id: NonBlank
    result_id: NonBlank
    engine_model: NonBlank
    model_version: NonBlank
    summary: NonBlank
    priority: Priority
    checks: list[Check]
    confirmation: Confirmation

    @model_validator(mode="after")
    def check_priority(self) -> Self:
        require_manual_without_checks(self.priority, self.checks)
        return self


class Delivery(BaseModel):
    """Исход передачи в ТОиР. Хранится отдельно от неизменяемой заявки."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    status: DeliveryStatus
    ticket_id: NonBlank | None = None
    reason: NonBlank | None = None
    attempt: Annotated[int, Field(ge=0)] = 0
    updated_at: AwareDatetime


class RetryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    confirm_duplicate_risk: bool = False


class DefectRequestView(BaseModel):
    """`request_id` — номер заявки в приложении, `ticket_id` — номер в ТОиР после успешной передачи."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: NonBlank
    delivery_status: DeliveryStatus
    ticket_id: NonBlank | None
    delivery_message: NonBlank
    delivery_error: NonBlank | None
    delivery_retry: DeliveryRetry
    payload: DefectRequest
