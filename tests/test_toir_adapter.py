import json

import httpx2
import pytest

from app.diagnostics.models import DiagnosticResult
from app.workorders.toir import (
    NO_MANUAL_REFERENCE,
    URGENCY,
    Delivered,
    NotTransferable,
    Rejected,
    Ticket,
    ToirClient,
    Uncertain,
    ticket_request,
)

MANUALS = {"demo-training-document": "УЧ-ДВС-А РЭ", "demo-other": "УЧ-ДВС-А КР"}


def citation(number: int, document_id: str = "demo-training-document", page: int = 3) -> dict:
    return {
        "citation_id": f"demo-citation-{number:03d}",
        "document_id": document_id,
        "document_revision": "demo-1",
        "pdf_page": page,
        "printed_page": "1",
        "excerpt": "Учебная процедура требует сопоставить машину и диагностическую сессию.",
    }


def diagnostic(anomaly_code: str | None = "F08") -> DiagnosticResult:
    return DiagnosticResult(
        schema_version="1.0-draft",
        source="demo",
        result_id="demo-result-002",
        session_id="demo-session-002",
        vehicle_id="demo-vehicle-01",
        engine_model="УЧ-ДВС-А",
        status="anomaly",
        model_version="demo-1",
        anomaly_code=anomaly_code,
        anomaly_score=0.73,
        confidence=0.61,
        audio_quality={"status": "pass", "reason_code": None},
        observations=["Вымышленный сигнал содержит повторяющийся звуковой признак."],
        failure_code=None,
    )


def confirmed(**changes) -> dict:
    request = {
        "schema_version": "1.0-draft",
        "kind": "defect_inspection",
        "request_id": "demo-request-001",
        "source": "demo",
        "vehicle_id": "demo-vehicle-01",
        "session_id": "demo-session-002",
        "result_id": "demo-result-002",
        "engine_model": "УЧ-ДВС-А",
        "model_version": "demo-1",
        "summary": "Учебная заявка по синтетическому акустическому отклонению.",
        "priority": "priority_review",
        "checks": [
            {"instruction": "Проверить форсунки.", "citations": [citation(1), citation(2, "demo-other", 7)]},
            {"instruction": "Проверить ТНВД.", "citations": [citation(3)]},
        ],
        "confirmation": {"actor_id": "demo-mechanic-01", "confirmed_at": "2026-11-26T10:00:00Z", "preview_revision": 1},
    }
    return request | changes


def test_maps_all_fields_and_collapses_duplicate_references():
    ticket = ticket_request(confirmed(), diagnostic(), MANUALS)
    assert ticket.model_dump(mode="json") == {
        "vehicle_id": "demo-vehicle-01",
        "session_id": "demo-session-002",
        "anomaly_type": "F08",
        "conclusion": "Учебная заявка по синтетическому акустическому отклонению.",
        "urgency": "high",
        "operations": ["Проверить форсунки.", "Проверить ТНВД."],
        "spare_parts": [],
        "references": [{"manual": "УЧ-ДВС-А РЭ", "pdf_page": 3}, {"manual": "УЧ-ДВС-А КР", "pdf_page": 7}],
    }


def test_manual_work_without_citations_names_no_manual():
    work = {"instruction": "Ручная дефектовка по коду F08. Ссылки на руководство нет.", "citations": []}
    ticket = ticket_request(confirmed(checks=[work], priority="manual_assessment"), diagnostic(), {})
    assert ticket.operations == [work["instruction"]] and ticket.spare_parts == [] and ticket.urgency == "medium"
    assert ticket.model_dump()["references"] == [{"manual": NO_MANUAL_REFERENCE, "pdf_page": 1}]
    assert "Ссылки на руководство нет" in NO_MANUAL_REFERENCE


@pytest.mark.parametrize(("priority", "urgency"), list(URGENCY.items()))
def test_priority_maps_to_urgency(priority, urgency):
    assert ticket_request(confirmed(priority=priority), diagnostic(), MANUALS).urgency == urgency


@pytest.mark.parametrize(
    ("request_changes", "anomaly_code", "manuals", "reason"),
    [
        ({}, "DEMO_UNCLASSIFIED_SOUND", MANUALS, "нет кода неисправности"),
        ({}, None, MANUALS, "нет кода неисправности"),
        ({"checks": [], "priority": "manual_assessment"}, "F08", MANUALS, "нет работ"),
        ({}, "F08", {}, "нет названия документа"),
        ({"result_id": "demo-result-001"}, "F08", MANUALS, "другому снимку"),
        ({"summary": " "}, "F08", MANUALS, "не соответствует схеме"),
        ({}, "F08\n", MANUALS, "нет кода неисправности"),
        ({"confirmation": None}, "F08", MANUALS, "не соответствует схеме"),
        ({"confirmation": {"actor_id": "demo-mechanic-01", "confirmed_at": "2026-11-26T10:00:00Z"}}, "F08", MANUALS,
         "не соответствует схеме"),
        ({"checks": [{"instruction": " ", "citations": []}]}, "F08", MANUALS, "не соответствует схеме"),
    ],
)
def test_refuses_request_that_toir_would_reject(request_changes, anomaly_code, manuals, reason):
    request = {key: value for key, value in confirmed(**request_changes).items() if value is not None}
    with pytest.raises(NotTransferable, match=reason) as error:
        ticket_request(request, diagnostic(anomaly_code), manuals)
    assert str(error.value).startswith("Заявка не подлежит передаче в ТОиР")


def client_for(handler) -> ToirClient:
    return ToirClient("http://toir.test", timeout=1.0, transport=httpx2.MockTransport(handler))


@pytest.fixture
def ticket() -> Ticket:
    return ticket_request(confirmed(), diagnostic(), MANUALS)


def test_created_ticket_returns_external_id(ticket):
    sent = []

    def handler(request):
        sent.append((request.method, request.url.path, json.loads(request.content)))
        return httpx2.Response(201, json={"ticket_id": "TKT-0001", "status": "created"})

    assert client_for(handler).submit(ticket) == Delivered(ticket_id="TKT-0001", status="created")
    assert sent == [("POST", "/tickets", ticket.model_dump(mode="json"))]


@pytest.mark.parametrize(
    ("status", "body"),
    [(404, {"detail": "session_id not found for this vehicle_id"}), (422, {"detail": [{"msg": "Field required"}]})],
)
def test_client_error_is_definite_rejection(ticket, status, body):
    outcome = client_for(lambda request: httpx2.Response(status, json=body)).submit(ticket)
    assert outcome == Rejected(status_code=status, body=body)
    assert outcome.delivery_status == "failed"


def raise_error(error):
    def handler(request):
        raise error("boom", request=request)

    return handler


@pytest.mark.parametrize(
    ("handler", "reason"),
    [
        (raise_error(httpx2.ConnectError), "network: ConnectError"),
        (raise_error(httpx2.ReadTimeout), "timeout"),
        (lambda request: httpx2.Response(503, text="unavailable"), "http 503"),
        (lambda request: httpx2.Response(201, json={"status": "created"}), "unexpected 201 body"),
    ],
)
def test_unknown_outcome_needs_reconciliation(ticket, handler, reason):
    calls = []

    def counted(request):
        calls.append(request)
        return handler(request)

    outcome = client_for(counted).submit(ticket)
    assert outcome == Uncertain(reason=reason)
    assert outcome.delivery_status == "pending_reconciliation"
    assert len(calls) == 1


def test_url_comes_from_environment(monkeypatch):
    monkeypatch.setenv("MOCK_TOIR_URL", "http://toir.env")
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx2.Response(201, json={"ticket_id": "TKT-0002", "status": "created"})

    client = ToirClient(transport=httpx2.MockTransport(handler))
    client.submit(ticket_request(confirmed(), diagnostic(), MANUALS))
    assert seen == ["http://toir.env/tickets"]
    monkeypatch.delenv("MOCK_TOIR_URL")
    with pytest.raises(ValueError, match="MOCK_TOIR_URL"):
        ToirClient()
