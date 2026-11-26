from datetime import UTC, datetime
from uuid import uuid4

from app.diagnostics.models import Answer, DiagnosticResult
from app.workorders.context import Actor
from app.workorders.errors import invalid_priority
from app.workorders.models import Check, Confirmation, DefectRequest, Draft, Priority


def sourced_checks(answer: Answer) -> list[Check]:
    """Проверки заключения со всеми их источниками. Проверки без источника в заявку не идут."""
    citations = {citation.citation_id: citation for citation in answer.citations}
    return [
        Check(instruction=claim.text, citations=[citations[key] for key in dict.fromkeys(claim.citation_ids)])
        for claim in answer.claims
        if claim.kind == "check" and claim.citation_ids
    ]


def build_draft(
    result: DiagnosticResult, answer: Answer, comment: str | None, priority: Priority | None
) -> Draft:
    checks = sourced_checks(answer)
    if not checks and priority not in (None, "manual_assessment"):
        raise invalid_priority()
    summary = f"Акустическое отклонение двигателя {result.engine_model} в сессии {result.session_id}"
    if result.anomaly_code is not None:
        summary += f" ({result.anomaly_code})"
    summary += "."
    if comment is not None:
        summary += f" Замечание механика: {comment}"
    return Draft(
        summary=summary,
        priority=priority or ("priority_review" if checks else "manual_assessment"),
        checks=checks,
    )


def confirm_draft(result: DiagnosticResult, draft: Draft, revision: int, actor: Actor) -> DefectRequest:
    """Заявка из ревизии предпросмотра. Номер, исполнителя и время ставит сервер."""
    return DefectRequest(
        schema_version="1.0-draft",
        kind="defect_inspection",
        request_id=str(uuid4()),
        source=result.source,
        vehicle_id=result.vehicle_id,
        session_id=result.session_id,
        result_id=result.result_id,
        engine_model=result.engine_model,
        model_version=result.model_version,
        **draft.model_dump(),
        confirmation=Confirmation(
            actor_id=actor.actor_id,
            confirmed_at=datetime.now(UTC).replace(microsecond=0),
            preview_revision=revision,
        ),
    )
