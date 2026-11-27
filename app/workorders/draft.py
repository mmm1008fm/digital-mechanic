from datetime import UTC, datetime
from uuid import uuid4

from app.diagnostics.models import Answer, ClaimKind, DiagnosticResult
from app.workorders.context import Actor
from app.workorders.errors import invalid_priority
from app.workorders.models import Check, Confirmation, DefectRequest, Draft, Priority


# Откуда брать работы: проверки, без них возможный ремонт, без него остальные утверждения со ссылкой.
WORK_KINDS: tuple[tuple[ClaimKind, ...], ...] = (("check",), ("repair",), ("norm", "cause", "risk"))
# Утверждение руководства, которое само не названо проверкой, идёт в заявку дословно под пометкой сервера.
LABELS: dict[ClaimKind, str] = {
    "repair": "Возможный ремонт по руководству",
    "norm": "Сверить с нормативом руководства",
    "cause": "Проверить возможную причину по руководству",
    "risk": "Учесть ограничение из руководства",
}
NO_MANUAL = "Ссылки на руководство нет"


def manual_work(result: DiagnosticResult) -> Check:
    """Единственная работа заявки, когда в заключении нет ни одного утверждения со ссылкой."""
    code = result.anomaly_code
    subject = f"по коду {code}" if code else "по результату акустической диагностики"
    if result.anomaly_title:
        subject += f" «{result.anomaly_title}»"
    return Check(
        instruction=f"Ручная дефектовка {subject}. {NO_MANUAL}: "
        f"в руководствах на двигатель {result.engine_model} данных для этой заявки не найдено.",
        citations=[],
    )


def works(result: DiagnosticResult, answer: Answer) -> list[Check]:
    """Работы заявки из утверждений заключения со ссылкой; без них — ручная дефектовка без ссылки."""
    citations = {citation.citation_id: citation for citation in answer.citations}
    for kinds in WORK_KINDS:
        found = [
            Check(
                instruction=f"{LABELS[claim.kind]}: {claim.text}" if claim.kind in LABELS else claim.text,
                citations=[citations[key] for key in dict.fromkeys(claim.citation_ids)],
            )
            for claim in answer.claims
            if claim.kind in kinds and claim.citation_ids
        ]
        if found:
            return found
    return [manual_work(result)]


def build_draft(
    result: DiagnosticResult, answer: Answer, comment: str | None, priority: Priority | None
) -> Draft:
    checks = works(result, answer)
    sourced = any(check.citations for check in checks)
    if not sourced and priority not in (None, "manual_assessment"):
        raise invalid_priority()
    from_checks = any(claim.kind == "check" and claim.citation_ids for claim in answer.claims)
    summary = f"Акустическое отклонение двигателя {result.engine_model} в сессии {result.session_id}"
    if result.anomaly_code is not None:
        summary += f" ({result.anomaly_code})"
    summary += "."
    if comment is not None:
        summary += f" Замечание механика: {comment}"
    return Draft(
        summary=summary,
        priority=priority or ("priority_review" if from_checks else "manual_assessment"),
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
