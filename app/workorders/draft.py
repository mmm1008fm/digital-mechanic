import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import uuid4

from app.diagnostics.assessment import without_content
from app.diagnostics.models import Answer, ClaimKind, DiagnosticResult
from app.knowledge.registry import KnowledgeStore
from app.knowledge.search import applicable_revisions
from app.workorders.context import Actor
from app.workorders.errors import invalid_priority
from app.workorders.models import Check, Confirmation, DefectRequest, Draft, ManualRef, Priority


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
NO_SECTION = "Ссылки на раздел руководства нет"


def engine_manuals(knowledge: KnowledgeStore, engine_model: str) -> list[ManualRef]:
    """Утверждённые руководства на двигатель. Недоступная база руководств даёт пустой список."""
    try:
        revisions = applicable_revisions(knowledge, engine_model).revisions
    except sqlite3.Error:
        return []
    return [ManualRef(document_id=document_id, document_revision=revision) for document_id, revision in revisions]


def fault_name(result: DiagnosticResult) -> str | None:
    """Код и название неисправности, как их отдал сервис диагностики после отсева текста, похожего на команду."""
    if result.anomaly_code is None:
        return None
    return f"{result.anomaly_code} «{result.anomaly_title}»" if result.anomaly_title else result.anomaly_code


def manual_work(result: DiagnosticResult, manuals: Sequence[ManualRef] = ()) -> Check:
    """Единственная работа заявки, когда в заключении нет ни одного утверждения со ссылкой.

    Если у двигателя есть утверждённые руководства, работа называет их целиком и прямо говорит,
    что раздела по отклонению в них не найдено. О содержании руководства работа ничего не утверждает.
    """
    name = fault_name(result)
    subject = f"по коду {name}" if name else "по результату акустической диагностики"
    if not manuals:
        return Check(
            instruction=f"Ручная дефектовка {subject}. {NO_MANUAL}: "
            f"в руководствах на двигатель {result.engine_model} данных для этой заявки не найдено.",
            citations=[],
        )
    names = ", ".join(dict.fromkeys(manual.document_id for manual in manuals))
    return Check(
        instruction=f"Ручная дефектовка {subject}. {NO_SECTION}: "
        f"в руководствах на двигатель {result.engine_model} раздела по этому отклонению не найдено. "
        f"В ссылках заявки руководство на двигатель указано целиком, с первой страницы: {names}.",
        citations=[],
        manuals=list(manuals),
    )


def works(result: DiagnosticResult, answer: Answer, manuals: Sequence[ManualRef] = ()) -> list[Check]:
    """Работы заявки из утверждений заключения со ссылкой; без них — ручная дефектовка без ссылки на раздел.

    Строка оглавления и заголовок без текста работой не становятся.
    """
    citations = {citation.citation_id: citation for citation in answer.citations}
    for kinds in WORK_KINDS:
        found = [
            Check(
                instruction=f"{LABELS[claim.kind]}: {claim.text}" if claim.kind in LABELS else claim.text,
                citations=[citations[key] for key in dict.fromkeys(claim.citation_ids)],
            )
            for claim in answer.claims
            if claim.kind in kinds and claim.citation_ids and not without_content(claim.text)
        ]
        if found:
            return found
    return [manual_work(result, manuals)]


def build_draft(
    result: DiagnosticResult,
    answer: Answer,
    comment: str | None,
    priority: Priority | None,
    manuals: Sequence[ManualRef] = (),
) -> Draft:
    """`summary` уходит в ТОиР как `conclusion`: в нём код и название неисправности из результата диагностики.

    `manuals` — утверждённые руководства на двигатель для заявки без ссылки на раздел.
    """
    checks = works(result, answer, manuals)
    sourced = any(check.citations for check in checks)
    if not sourced and priority not in (None, "manual_assessment"):
        raise invalid_priority()
    from_checks = any(
        claim.kind == "check" and claim.citation_ids and not without_content(claim.text) for claim in answer.claims
    )
    name = fault_name(result)
    summary = f"Предполагаемая неисправность по акустической диагностике: {name}. " if name else ""
    summary += f"Акустическое отклонение двигателя {result.engine_model} в сессии {result.session_id}."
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
