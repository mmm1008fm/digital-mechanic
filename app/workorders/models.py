from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.diagnostics.models import Citation, NonBlank

Priority = Literal["routine", "priority_review", "manual_assessment"]
Revision = Annotated[int, Field(ge=1)]
Comment = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def require_manual_without_checks(priority: Priority, checks: list["Check"]) -> None:
    if not checks and priority != "manual_assessment":
        raise ValueError("A request without sourced checks needs manual assessment")


class Check(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    instruction: NonBlank
    citations: Annotated[list[Citation], Field(min_length=1)]

    @model_validator(mode="after")
    def check_unique_citations(self) -> Self:
        if len(set(self.citations)) != len(self.citations):
            raise ValueError("Citations of a check must be unique")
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
