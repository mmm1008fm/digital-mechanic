"""Правила передачи подтверждённой заявки в ТОиР и одна попытка передачи."""

import sqlite3
from collections.abc import Mapping
from typing import NamedTuple

from app.diagnostics.assessment import Assessor, flat
from app.diagnostics.models import DiagnosticResult
from app.knowledge.registry import KnowledgeStore
from app.workorders.draft import procedures
from app.workorders.models import Check, DefectRequest, DefectRequestView, Delivery, DeliveryRetry, DeliveryStatus
from app.workorders.toir import NO_PROCEDURE, Delivered, NotTransferable, Outcome, Rejected, Ticket, ticket_request

REASON_LIMIT = 160


class Rule(NamedTuple):
    retry: DeliveryRetry
    message: str


# У ТОиР нет ключа идемпотентности и чтения заявки, поэтому сервер передачу сам не повторяет:
# повтор подтверждения возвращает сохранённый исход, новая попытка — только явное действие механика.
# Без настроенного ТОиР повтор недоступен при любом статусе.
RULES: dict[DeliveryStatus, Rule] = {
    # ТОиР не был настроен при подтверждении.
    "local": Rule("allowed", "Заявка сохранена в приложении, в ТОиР не передавалась."),
    # Попытка занята, исход не записан. Повтор принимается, когда попытка уже не может быть в пути.
    "queued": Rule(
        "allowed", "Заявка сохранена, передача в ТОиР не завершена. Обновите статус или повторите передачу."
    ),
    # 201 с номером заявки.
    "delivered": Rule("none", "Заявка {ticket_id} создана в ТОиР."),
    # Однозначный отказ: 4xx, кроме 408 и 429.
    "failed": Rule(
        "allowed", "ТОиР отклонил заявку ({reason}). Заявка сохранена в приложении, передачу можно повторить."
    ),
    # Сеть, таймаут, 5xx, 408, 429, неразборчивый ответ: заявка могла быть создана.
    "pending_reconciliation": Rule(
        "confirm_duplicate_risk",
        "Ответ ТОиР не получен, заявка могла быть создана. Перед повтором проверьте, нет ли её в ТОиР.",
    ),
}
# `local` с причиной: заявка не приводится к контракту ТОиР, повтор ничего не изменит.
NOT_TRANSFERABLE = Rule("none", "Заявка сохранена в приложении и в ТОиР не передана: {reason}.")
PREVIOUS_ATTEMPT = {
    "queued": "Исход предыдущей попытки не записан.",
    "failed": "ТОиР отклонил предыдущую передачу ({reason}).",
    "pending_reconciliation": "Заявка могла быть создана. Проверьте её статус в ТОиР.",
}


def rule(delivery: Delivery, toir_configured: bool) -> Rule:
    if delivery.status == "local" and delivery.reason:
        return NOT_TRANSFERABLE
    found = RULES[delivery.status]
    return found if toir_configured else found._replace(retry="none")


def request_view(
    payload: DefectRequest, delivery: Delivery, toir_configured: bool, blocked_reason: str | None = None
) -> DefectRequestView:
    retry, message = rule(delivery, toir_configured)
    message = message.format(ticket_id=delivery.ticket_id, reason=delivery.reason)
    if blocked_reason is not None:
        retry = "none"
        if delivery.status == "local":
            message = NOT_TRANSFERABLE.message.format(reason=blocked_reason)
        else:
            previous = PREVIOUS_ATTEMPT[delivery.status].format(reason=delivery.reason)
            message = f"{previous} Повтор передачи недоступен. Причина — {blocked_reason}."
    return DefectRequestView(
        request_id=payload.request_id,
        delivery_status=delivery.status,
        ticket_id=delivery.ticket_id,
        delivery_message=message,
        delivery_error=blocked_reason or delivery.reason,
        delivery_retry=retry,
        payload=payload,
    )


def manual_titles(knowledge: KnowledgeStore, checks: list[Check], engine_model: str) -> dict[str, str]:
    """Сверяет ссылки с подтверждёнными страницами руководств точной модели двигателя."""
    citations = {citation for check in checks for citation in check.citations}
    fragments = knowledge.evidence([citation.citation_id for citation in citations])
    titles = {}
    for citation in citations:
        fragment = fragments.get(citation.citation_id)
        if (
            fragment is None or not fragment["verified"] or fragment["kind"] in ("heading", "toc")
            or (fragment["document_id"], fragment["revision"], fragment["pdf_page"])
            != (citation.document_id, citation.document_revision, citation.pdf_page)
            or flat(citation.excerpt.strip("… ")) not in flat(fragment["search_text"])
        ):
            raise NotTransferable(NO_PROCEDURE)
        record = knowledge.document(citation.document_id, citation.document_revision)
        if (
            record is None or record.meta.status != "approved" or engine_model not in record.meta.engine_models
            or citation.pdf_page > record.page_count
        ):
            raise NotTransferable(NO_PROCEDURE)
        titles[citation.document_id] = record.meta.title
    return titles


def outcome_fields(outcome: Outcome) -> tuple[DeliveryStatus, str | None, str | None]:
    """Статус, номер заявки ТОиР и краткая причина."""
    if isinstance(outcome, Delivered):
        return "delivered", outcome.ticket_id, None
    if isinstance(outcome, Rejected):
        detail = outcome.body.get("detail") if isinstance(outcome.body, Mapping) else None
        reason = f"http {outcome.status_code}" + (f": {detail}" if isinstance(detail, str) else "")
        return "failed", None, " ".join(reason.split())[:REASON_LIMIT]
    return "pending_reconciliation", None, outcome.reason[:REASON_LIMIT]


def ticket_for(
    payload: DefectRequest, diagnostic: DiagnosticResult | None, knowledge: KnowledgeStore, assessor: Assessor
) -> Ticket:
    if diagnostic is None:
        raise NotTransferable("нет снимка диагностики")
    if not payload.checks or any(not check.citations for check in payload.checks):
        raise NotTransferable(NO_PROCEDURE)
    # В сохранённой заявке нет типа утверждения. Сверка работает и для заявок
    # старого формата, где причины, риски и нормативы могли записываться как работы.
    answer = assessor(diagnostic)
    eligible = procedures(answer, "check") + procedures(answer, "repair")
    if answer.result_id != diagnostic.result_id or any(check not in eligible for check in payload.checks):
        raise NotTransferable(NO_PROCEDURE)
    try:
        titles = manual_titles(knowledge, payload.checks, diagnostic.engine_model)
    except sqlite3.Error as error:
        raise NotTransferable("база руководств недоступна. Выполните ручную дефектовку") from error
    return ticket_request(payload.model_dump(mode="json"), diagnostic, titles)
