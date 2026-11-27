import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import httpx2
import pytest
from fastapi.testclient import TestClient

from agent_support import demo_knowledge
from app.diagnostics.adapter import DemoAdapter
from app.diagnostics.assessment import abstaining_assessor
from app.diagnostics.models import Citation
from app.knowledge.evidence import citation as evidence_citation
from app.main import create_app
from app.storage.workorders import WorkorderStore
from app.workorders.context import current_actor
from app.workorders.delivery import RULES
from app.workorders.toir import NO_PROCEDURE, ToirClient
from test_defect_preview import SESSIONS, error_code, only, put, sourced_assessor
from test_defect_requests import confirm

SESSION = f"{SESSIONS}/demo-session-002"
MANUAL = "Руководство по ремонту двигателя УЧ-ДВС-А"
TICKET = {
    "vehicle_id": "demo-vehicle-01",
    "session_id": "demo-session-002",
    "anomaly_type": "F08",
    "conclusion": "Предполагаемая неисправность по акустической диагностике: F08. "
    "Акустическое отклонение двигателя УЧ-ДВС-А в сессии demo-session-002.",
    "urgency": "high",
    "operations": ["Сверить карточку машины.", "Проверить крепление."],
    "spare_parts": [],
    "references": [{"manual": MANUAL, "pdf_page": 3}, {"manual": MANUAL, "pdf_page": 4}],
}


class FaultAdapter(DemoAdapter):
    """Учебное отклонение с кодом из справочника ТОиР."""

    def __init__(self, code="F08"):
        super().__init__()
        self.code = code

    def get_result(self, vehicle_id, session_id):
        result = super().get_result(vehicle_id, session_id)
        return result.model_copy(update={"anomaly_code": self.code}) if result.anomaly_code else result


class Toir:
    """Подменный ТОиР: отвечает по очереди из `replies`, последний ответ повторяется."""

    def __init__(self, *replies):
        self.replies = list(replies) or [201]
        self.sent = []

    def __call__(self, request):
        self.sent.append(json.loads(request.content))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, type):
            raise reply("boom", request=request) if issubclass(reply, httpx2.HTTPError) else reply("boom")
        if reply == 201:
            return httpx2.Response(201, json={"ticket_id": f"TKT-{len(self.sent):04d}", "status": "created"})
        return httpx2.Response(reply, json={"detail": "session_id not found for this vehicle_id"})

    def client(self):
        return ToirClient("http://toir.test", timeout=1.0, transport=httpx2.MockTransport(self))


@pytest.fixture(autouse=True)
def environment(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGITAL_MECHANIC_KNOWLEDGE_DB", str(tmp_path / "knowledge.sqlite3"))
    monkeypatch.delenv("MOCK_TOIR_URL", raising=False)


@pytest.fixture
def path(tmp_path):
    return tmp_path / "snapshots.sqlite3"


def documented_assessor(knowledge, assess=sourced_assessor, document_id="demo-manual-a", revision="demo-1"):
    pages = (3, 4) if document_id == "demo-manual-a" else (2, 2)
    rows = knowledge.fragments(document_id, revision)
    sources = [
        Citation.model_validate(evidence_citation(next(
            row for row in rows if row["pdf_page"] == page and row["kind"] == "paragraph"
        )))
        for page in pages
    ]

    def cited(result):
        answer = assess(result)
        ids = {citation.citation_id: source.citation_id for citation, source in zip(answer.citations, sources)}
        return answer.model_copy(update={
            "citations": list(dict.fromkeys(sources)),
            "claims": [
                claim.model_copy(update={"citation_ids": [ids[key] for key in claim.citation_ids]})
                for claim in answer.claims
            ],
        })

    return cited


def app(path, toir=None, assessor=sourced_assessor, code="F08", **options):
    knowledge = demo_knowledge(path.parent)
    if assessor is sourced_assessor:
        assessor = documented_assessor(knowledge)
    application = create_app(FaultAdapter(code), path, assessor, knowledge=knowledge, toir=toir and toir.client())
    return TestClient(application, **options)


def confirmed(client):
    put(client, None)
    return confirm(client, 1)


def retry(client, request_id, **body):
    return client.post(f"/api/defect-requests/{request_id}/delivery", json=body or None)


def delivery(path):
    with closing(sqlite3.connect(path)) as database:
        return database.execute("SELECT status, ticket_id, reason, attempt FROM defect_deliveries").fetchall()


def delivery_fields(body):
    return {key: body[key] for key in ("delivery_status", "ticket_id", "delivery_retry")}


def test_confirmation_delivers_ticket(path):
    toir = Toir()
    with app(path, toir) as client:
        response = confirmed(client)
        assert response.status_code == 201
        body = response.json()
        assert delivery_fields(body) == {
            "delivery_status": "delivered", "ticket_id": "TKT-0001", "delivery_retry": "none",
        }
        assert body["delivery_message"] == "Заявка TKT-0001 создана в ТОиР."
        assert body["delivery_error"] is None
        assert toir.sent == [TICKET]
        assert client.get(f"/api/defect-requests/{body['request_id']}").json() == body
    assert delivery(path) == [("delivered", "TKT-0001", None, 1)]
    with closing(sqlite3.connect(path)) as database:
        (payload,) = database.execute("SELECT payload FROM defect_requests").fetchone()
    assert json.loads(payload) == body["payload"]


def test_repeated_confirmation_does_not_send_again(path):
    toir = Toir()
    with app(path, toir) as client:
        original = confirmed(client).json()
        repeated = confirm(client, 1)
        assert repeated.status_code == 200
        assert repeated.json() == original
        assert retry(client, original["request_id"]).json() == original
    with app(path, toir) as restarted:
        assert confirm(restarted, 1).json() == original
    assert len(toir.sent) == 1


def test_parallel_confirmations_send_once(path):
    toir = Toir()
    with app(path, toir) as client:
        put(client, None)
        with ThreadPoolExecutor(max_workers=8) as workers:
            responses = list(workers.map(lambda _: confirm(client, 1), range(8)))
        assert sorted(response.status_code for response in responses) == [200] * 7 + [201]
        assert {response.json()["delivery_status"] for response in responses} <= {"queued", "delivered"}
        assert confirm(client, 1).json()["ticket_id"] == "TKT-0001"
    assert len(toir.sent) == 1


def test_definite_rejection_can_be_retried(path):
    toir = Toir(404, 201)
    with app(path, toir) as client:
        body = confirmed(client).json()
        assert delivery_fields(body) == {"delivery_status": "failed", "ticket_id": None, "delivery_retry": "allowed"}
        assert body["delivery_error"] == "http 404: session_id not found for this vehicle_id"
        assert f"ТОиР отклонил заявку ({body['delivery_error']})." in body["delivery_message"]
        assert confirm(client, 1).json() == body
        assert len(toir.sent) == 1

        retried = retry(client, body["request_id"])
        assert retried.status_code == 200
        assert delivery_fields(retried.json()) == {
            "delivery_status": "delivered", "ticket_id": "TKT-0002", "delivery_retry": "none",
        }
        assert retried.json()["delivery_error"] is None
        assert retried.json()["payload"] == body["payload"]
        assert retry(client, body["request_id"]).json() == retried.json()
    assert toir.sent == [TICKET, TICKET]
    assert delivery(path) == [("delivered", "TKT-0002", None, 2)]


@pytest.mark.parametrize(
    ("reply", "reason"),
    [(httpx2.ConnectError, "network: ConnectError"), (httpx2.ReadTimeout, "timeout"), (503, "http 503")],
)
def test_unknown_outcome_needs_explicit_duplicate_consent(path, reply, reason):
    toir = Toir(reply, 201)
    with app(path, toir) as client:
        body = confirmed(client).json()
        assert delivery_fields(body) == {
            "delivery_status": "pending_reconciliation", "ticket_id": None, "delivery_retry": "confirm_duplicate_risk",
        }
        assert body["delivery_message"] == RULES["pending_reconciliation"].message
        assert body["delivery_error"] == reason
        assert delivery(path) == [("pending_reconciliation", None, reason, 1)]
        assert confirm(client, 1).json() == body

        for consent in ({}, {"confirm_duplicate_risk": False}):
            refused = retry(client, body["request_id"], **consent)
            assert refused.status_code == 409
            assert error_code(refused) == "duplicate_risk"
        assert len(toir.sent) == 1

        retried = retry(client, body["request_id"], confirm_duplicate_risk=True).json()
        assert retried["delivery_status"] == "delivered"
        assert retried["ticket_id"] == "TKT-0002"
    assert len(toir.sent) == 2


def test_crash_while_sending_is_unknown_outcome(path):
    toir = Toir(RuntimeError)
    with app(path, toir, raise_server_exceptions=False) as client:
        put(client, None)
        assert confirm(client, 1).status_code == 500
        assert confirm(client, 1).json()["delivery_status"] == "pending_reconciliation"
    assert len(toir.sent) == 1


def test_without_toir_request_stays_local(path):
    with app(path) as client:
        body = confirmed(client).json()
        assert delivery_fields(body) == {"delivery_status": "local", "ticket_id": None, "delivery_retry": "none"}
        assert body["delivery_message"] == RULES["local"].message
        assert retry(client, body["request_id"]).json() == body
    assert delivery(path) == [("local", None, None, 0)]

    toir = Toir()
    with app(path, toir) as configured:
        assert confirm(configured, 1).json() == body | {"delivery_retry": "allowed"}
        assert toir.sent == []
        assert retry(configured, body["request_id"]).json()["ticket_id"] == "TKT-0001"


def test_request_without_manual_data_stays_local(path):
    toir = Toir()
    with app(path, toir, abstaining_assessor) as client:
        body = confirmed(client).json()
        assert delivery_fields(body) == {
            "delivery_status": "local", "ticket_id": None, "delivery_retry": "none",
        }
        assert body["delivery_error"] == NO_PROCEDURE
        assert "Выполните ручную дефектовку" in body["delivery_message"]
        [work] = body["payload"]["checks"]
        assert work["instruction"].startswith("Ручная дефектовка по коду F08.")
        assert work["citations"] == [] and work["manuals"]
        assert retry(client, body["request_id"], confirm_duplicate_risk=True).json() == body
    assert toir.sent == []


@pytest.mark.parametrize(("kind", "status"), [("cause", "local"), ("risk", "pending_reconciliation"), ("norm", "failed")])
def test_legacy_request_with_only_information_cannot_be_retried(path, kind, status):
    assessor = documented_assessor(demo_knowledge(path.parent), only(kind))
    # Старые заявки хранили информационные утверждения как работы.
    answer = assessor(FaultAdapter().get_result("demo-vehicle-01", "demo-session-002"))
    with app(path, assessor=assessor) as client:
        draft = put(client, None).json()["draft"]
        draft["checks"] = [{
            "instruction": answer.claims[-1].text,
            "citations": [answer.citations[-1].model_dump(mode="json")],
        }]
        with closing(sqlite3.connect(path)) as database, database:
            database.execute("UPDATE defect_previews SET draft = ?", (json.dumps(draft),))
        body = confirm(client, 1).json()
    if status != "local":
        with closing(sqlite3.connect(path)) as database, database:
            database.execute("UPDATE defect_deliveries SET status = ?, reason = 'legacy', attempt = 1", (status,))
    original_delivery = delivery(path)
    toir = Toir()
    with app(path, toir, assessor) as client:
        found = client.get(f"/api/defect-requests/{body['request_id']}").json()
        assert found["delivery_error"] == NO_PROCEDURE
        assert found["delivery_status"] == status
        assert found["delivery_retry"] == "none"
        if status != "local":
            assert "Повтор передачи недоступен" in found["delivery_message"]
        assert retry(client, body["request_id"], confirm_duplicate_risk=True).json() == found
    assert delivery(path) == original_delivery
    assert toir.sent == []


@pytest.mark.parametrize(
    ("document_id", "revision"),
    [("demo-manual-b", "demo-1"), ("demo-manual-a", "demo-2")],
)
def test_procedure_from_inapplicable_manual_stays_local(path, document_id, revision):
    assessor = documented_assessor(demo_knowledge(path.parent), document_id=document_id, revision=revision)
    toir = Toir()
    with app(path, toir, assessor) as client:
        body = confirmed(client).json()
    assert body["delivery_error"] == NO_PROCEDURE
    assert body["ticket_id"] is None and toir.sent == []


def test_documented_repair_can_be_sent_once(path):
    assessor = documented_assessor(demo_knowledge(path.parent), only("repair"))
    toir = Toir()
    with app(path, toir, assessor) as client:
        body = confirmed(client).json()
        assert body["ticket_id"] == "TKT-0001"
        assert retry(client, body["request_id"]).json() == body
    [ticket] = toir.sent
    assert ticket["references"] == [{"manual": MANUAL, "pdf_page": 4}]


@pytest.mark.parametrize(
    ("assessor", "code", "reason"),
    [
        (sourced_assessor, "DEMO_UNCLASSIFIED_SOUND", "в снимке диагностики нет кода неисправности F01…F14"),
    ],
)
def test_request_outside_toir_contract_is_not_sent(path, assessor, code, reason):
    toir = Toir()
    with app(path, toir, assessor, code) as client:
        response = confirmed(client)
        assert response.status_code == 201
        body = response.json()
        assert delivery_fields(body) == {"delivery_status": "local", "ticket_id": None, "delivery_retry": "none"}
        assert body["delivery_message"] == f"Заявка сохранена в приложении и в ТОиР не передана: {reason}."
        assert body["delivery_error"] == reason
        assert retry(client, body["request_id"]).json() == body
    assert toir.sent == []
    assert delivery(path) == [("local", None, reason, 1)]


def test_interrupted_delivery_is_retried_only_after_it_cannot_be_in_flight(path):
    toir = Toir(422, 201)
    with app(path, toir) as client:
        body = confirmed(client).json()
        with closing(sqlite3.connect(path)) as database, database:
            database.execute("UPDATE defect_deliveries SET status = 'queued', reason = NULL")
        queued = client.get(f"/api/defect-requests/{body['request_id']}").json()
        assert delivery_fields(queued) == {"delivery_status": "queued", "ticket_id": None, "delivery_retry": "allowed"}
        response = retry(client, body["request_id"])
        assert response.status_code == 409
        assert response.json()["error"] == {
            "code": "delivery_in_progress",
            "message": "Передача в ТОиР ещё выполняется. Обновите статус заявки через минуту.",
            "retryable": True,
        }
        assert len(toir.sent) == 1

        with closing(sqlite3.connect(path)) as database, database:
            database.execute("UPDATE defect_deliveries SET updated_at = '2026-11-26T10:00:00Z'")
        assert retry(client, body["request_id"]).json()["ticket_id"] == "TKT-0002"


def test_late_outcome_of_old_attempt_is_ignored(path):
    with app(path, Toir(503)) as client:
        request_id = confirmed(client).json()["request_id"]
    store = WorkorderStore(path)
    _, claimed, sending = store.claim_delivery(current_actor(), request_id, confirm_duplicate_risk=True)
    assert (claimed.status, claimed.attempt, sending) == ("queued", 2, True)
    assert store.record_delivery(request_id, 1, "delivered", "TKT-0009", None) == claimed
    assert store.record_delivery(request_id, 2, "delivered", "TKT-0010", None).ticket_id == "TKT-0010"
    assert store.record_delivery(request_id, 2, "failed", None, "http 404").ticket_id == "TKT-0010"


def test_retry_of_unknown_request(path):
    for toir in (None, Toir()):
        with app(path, toir) as client:
            response = retry(client, "unknown")
            assert response.status_code == 404
            assert error_code(response) == "not_found"


def test_retry_rejects_unknown_fields(path):
    with app(path, Toir()) as client:
        body = confirmed(client).json()
        response = client.post(f"/api/defect-requests/{body['request_id']}/delivery", json={"force": True})
        assert response.status_code == 422


def test_session_reports_preview_revision_and_request(path):
    def state(client, session=SESSION):
        view = client.get(session).json()
        return view["preview_revision"], view["defect_request_id"]

    with app(path) as client:
        assert state(client) == (None, None)
        put(client, None)
        assert state(client) == (1, None)
        assert put(client, 1, comment="Стук на холостых.").json()["preview_revision"] == 2
        assert state(client) == (2, None)
        request_id = confirm(client, 2).json()["request_id"]
    with app(path) as reloaded:
        assert state(reloaded) == (2, request_id)
        assert state(reloaded, f"{SESSIONS}/demo-session-001") == (None, None)
        assert error_code(put(reloaded, 2)) == "already_confirmed"
        assert confirm(reloaded, 2).json()["request_id"] == request_id


@pytest.mark.parametrize(
    ("response", "status", "reason"),
    [
        (httpx2.Response(422, json={"detail": [{"loc": ["body", "operations"], "msg": "too short"}]}), "failed", "http 422"),
        (httpx2.Response(418, json={"detail": "Я чайник."}), "failed", "http 418: Я чайник."),
        (httpx2.Response(201, json={"ticket_id": "", "status": "created"}), "pending_reconciliation", "unexpected 201 body"),
        (httpx2.Response(201, text="<html>"), "pending_reconciliation", "unexpected 201 body"),
        (httpx2.Response(429), "pending_reconciliation", "http 429"),
    ],
)
def test_toir_replies_map_to_statuses(path, response, status, reason):
    client = ToirClient("http://toir.test", timeout=1.0, transport=httpx2.MockTransport(lambda request: response))
    knowledge = demo_knowledge(path.parent)
    application = create_app(FaultAdapter(), path, documented_assessor(knowledge), knowledge=knowledge, toir=client)
    with TestClient(application) as session:
        body = confirmed(session).json()
    assert (body["delivery_status"], body["ticket_id"], body["delivery_error"]) == (status, None, reason)


def test_request_from_database_before_delivery_table_reads_as_local(path):
    with app(path) as client:
        body = confirmed(client).json()
    with closing(sqlite3.connect(path)) as database, database:
        database.execute("DROP TABLE defect_deliveries")
    toir = Toir()
    with app(path, toir) as configured:
        found = configured.get(f"/api/defect-requests/{body['request_id']}").json()
        assert delivery_fields(found) == {"delivery_status": "local", "ticket_id": None, "delivery_retry": "allowed"}
        assert confirm(configured, 1).json()["delivery_status"] == "local"
        assert toir.sent == []
        assert retry(configured, body["request_id"]).json()["ticket_id"] == "TKT-0001"
    assert delivery(path) == [("delivered", "TKT-0001", None, 1)]

