"""Правила передачи подтверждённой заявки в ТОиР и одна попытка передачи."""

from collections.abc import Mapping
from typing import NamedTuple

from app.diagnostics.models import DiagnosticResult
from app.knowledge.registry import KnowledgeStore
from app.workorders.models import DefectRequest, DefectRequestView, Delivery, DeliveryRetry, DeliveryStatus
from app.workorders.toir import Delivered, NotTransferable, Outcome, Rejected, Ticket, ticket_request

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


def rule(delivery: Delivery, toir_configured: bool) -> Rule:
    if delivery.status == "local" and delivery.reason:
        return NOT_TRANSFERABLE
    found = RULES[delivery.status]
    return found if toir_configured else found._replace(retry="none")


def request_view(payload: DefectRequest, delivery: Delivery, toir_configured: bool) -> DefectRequestView:
    retry, message = rule(delivery, toir_configured)
    return DefectRequestView(
        request_id=payload.request_id,
        delivery_status=delivery.status,
        ticket_id=delivery.ticket_id,
        delivery_message=message.format(ticket_id=delivery.ticket_id, reason=delivery.reason),
        delivery_error=delivery.reason,
        delivery_retry=retry,
        payload=payload,
    )


def manual_titles(knowledge: KnowledgeStore, payload: DefectRequest) -> dict[str, str]:
    """Названия документов из реестра руководств для `references.manual`."""
    titles = {}
    for check in payload.checks:
        for source in (*check.citations, *check.manuals):
            record = knowledge.document(source.document_id, source.document_revision)
            if record is not None:
                titles[source.document_id] = record.meta.title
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


def ticket_for(payload: DefectRequest, diagnostic: DiagnosticResult | None, knowledge: KnowledgeStore) -> Ticket:
    if diagnostic is None:
        raise NotTransferable("нет снимка диагностики")
    return ticket_request(payload.model_dump(mode="json"), diagnostic, manual_titles(knowledge, payload))
