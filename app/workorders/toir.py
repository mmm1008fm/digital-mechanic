"""Передача подтверждённой заявки в Mock ТОиР заказчика (`POST /tickets`, раздел 5 ТЗ)."""

import os
import re
from collections.abc import Mapping
from typing import Annotated, Any, Literal

import httpx2
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from app.diagnostics.models import DiagnosticResult, NonBlank

ANOMALY_TYPE = re.compile(r"^F(0[1-9]|1[0-4])$")
Urgency = Literal["low", "medium", "high"]
# Приоритет подтверждённой заявки → urgency ТОиР.
NO_MANUAL_REFERENCE = "Ссылки на руководство нет: ручная дефектовка по результату акустической диагностики"
URGENCY: dict[str, Urgency] = {"routine": "low", "manual_assessment": "medium", "priority_review": "high"}


class NotTransferable(ValueError):
    def __init__(self, reason: str) -> None:
        super().__init__(f"Заявка не подлежит передаче в ТОиР: {reason}")
        self.reason = reason


class _Citation(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    document_id: NonBlank
    pdf_page: Annotated[int, Field(ge=1)]


class _Manual(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    document_id: NonBlank


class _Check(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    instruction: NonBlank
    citations: list[_Citation]
    manuals: list[_Manual] = []


class _Confirmation(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    actor_id: NonBlank
    confirmed_at: AwareDatetime
    preview_revision: Annotated[int, Field(ge=1)]


class _ConfirmedRequest(BaseModel):
    """Поля подтверждённой заявки (`defect-request.schema.json`), нужные ТОиР."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    vehicle_id: NonBlank
    session_id: NonBlank
    result_id: NonBlank
    summary: NonBlank
    priority: Literal["routine", "priority_review", "manual_assessment"]
    checks: list[_Check]
    confirmation: _Confirmation


class Reference(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    manual: NonBlank
    pdf_page: Annotated[int, Field(ge=1)]


class Ticket(BaseModel):
    """Тело `POST /tickets` по контракту Mock ТОиР."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    vehicle_id: NonBlank
    session_id: NonBlank
    anomaly_type: Annotated[str, Field(pattern=ANOMALY_TYPE.pattern)]
    conclusion: NonBlank
    urgency: Urgency
    operations: Annotated[list[NonBlank], Field(min_length=1)]
    spare_parts: list[NonBlank]
    references: Annotated[list[Reference], Field(min_length=1)]


def ticket_request(
    request: Mapping[str, Any], diagnostic: DiagnosticResult, manuals: Mapping[str, str]
) -> Ticket:
    """Собирает тело заявки ТОиР; `manuals` сопоставляет `document_id` с названием документа."""
    try:
        confirmed = _ConfirmedRequest.model_validate(request)
    except ValidationError as error:
        raise NotTransferable("заявка не соответствует схеме") from error
    if (confirmed.result_id, confirmed.vehicle_id, confirmed.session_id) != (
        diagnostic.result_id, diagnostic.vehicle_id, diagnostic.session_id
    ):
        raise NotTransferable("заявка относится к другому снимку диагностики")
    if diagnostic.anomaly_code is None or not ANOMALY_TYPE.fullmatch(diagnostic.anomaly_code):
        raise NotTransferable("в снимке диагностики нет кода неисправности F01…F14")
    if not confirmed.checks:
        raise NotTransferable("в заявке нет работ")
    references = []
    for citation in (citation for check in confirmed.checks for citation in check.citations):
        manual = manuals.get(citation.document_id)
        if not manual:
            raise NotTransferable(f"нет названия документа {citation.document_id}")
        reference = Reference(manual=manual, pdf_page=citation.pdf_page)
        if reference not in references:
            references.append(reference)
    if not references:
        # Раздела по отклонению в руководствах нет. Раздел 5 ТЗ требует в `manual` документ из базы знаний,
        # поэтому называется руководство на двигатель целиком, с первой страницы; текст работы говорит об этом прямо.
        for manual in (manual for check in confirmed.checks for manual in check.manuals):
            title = manuals.get(manual.document_id)
            if not title:
                raise NotTransferable(f"нет названия документа {manual.document_id}")
            reference = Reference(manual=title, pdf_page=1)
            if reference not in references:
                references.append(reference)
    if not references:
        # У двигателя нет утверждённого руководства. Контракт ТОиР требует хотя бы одну ссылку,
        # документ здесь не называется: источник работы — результат диагностики.
        references = [Reference(manual=NO_MANUAL_REFERENCE, pdf_page=1)]
    return Ticket(
        vehicle_id=confirmed.vehicle_id,
        session_id=confirmed.session_id,
        anomaly_type=diagnostic.anomaly_code,
        conclusion=confirmed.summary,
        urgency=URGENCY[confirmed.priority],
        operations=[check.instruction for check in confirmed.checks],
        spare_parts=[],
        references=references,
    )


class Delivered(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    delivery_status: Literal["delivered"] = "delivered"
    ticket_id: NonBlank
    status: NonBlank


class Rejected(BaseModel):
    """Однозначный отказ ТОиР: заявка не создана, повтор без правки бесполезен."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    delivery_status: Literal["failed"] = "failed"
    status_code: int
    body: Any


class Uncertain(BaseModel):
    """Исход неизвестен: перед повтором нужна сверка с ТОиР."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    delivery_status: Literal["pending_reconciliation"] = "pending_reconciliation"
    reason: NonBlank


Outcome = Delivered | Rejected | Uncertain


class _Created(BaseModel):
    ticket_id: NonBlank
    status: Literal["created"]


def _body(response: httpx2.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return response.text


class ToirClient:
    """Один запрос без повторов; адрес по умолчанию из `MOCK_TOIR_URL`."""

    def __init__(
        self, base_url: str | None = None, timeout: float = 10.0, transport: httpx2.BaseTransport | None = None
    ) -> None:
        base_url = base_url or os.environ.get("MOCK_TOIR_URL")
        if not base_url:
            raise ValueError("Не задан адрес ТОиР: MOCK_TOIR_URL")
        self._client = httpx2.Client(base_url=base_url, timeout=timeout, transport=transport)

    def close(self) -> None:
        self._client.close()

    def submit(self, ticket: Ticket) -> Outcome:
        try:
            response = self._client.post("/tickets", json=ticket.model_dump(mode="json"))
        except httpx2.TimeoutException:
            return Uncertain(reason="timeout")
        except httpx2.HTTPError as error:
            return Uncertain(reason=f"network: {type(error).__name__}")
        if response.status_code == 201:
            try:
                created = _Created.model_validate_json(response.content)
            except ValidationError:
                return Uncertain(reason="unexpected 201 body")
            return Delivered(ticket_id=created.ticket_id, status=created.status)
        if 400 <= response.status_code < 500 and response.status_code not in (408, 429):
            return Rejected(status_code=response.status_code, body=_body(response))
        return Uncertain(reason=f"http {response.status_code}")
