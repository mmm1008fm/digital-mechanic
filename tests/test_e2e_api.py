import json
import sqlite3
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.diagnostics.adapter import DemoAdapter
from app.knowledge.extract import page_lines
from app.knowledge.registry import KnowledgeStore
from app.main import DEMO_MANIFEST, create_app
from app.workorders.models import DefectRequestView

SESSIONS = "/api/vehicles/demo-vehicle-01/sessions"
SESSION = f"{SESSIONS}/demo-session-002"
RESULT = "demo-result-002"
QUESTION = "Какой зазор впускного клапана?"
TABLES = ("diagnostic_snapshots", "defect_previews", "defect_requests")


class ScriptedAdapter(DemoAdapter):
    """Учебный адаптер, у которого тест может подменить ответ ML для сессии."""

    def __init__(self) -> None:
        super().__init__()
        self.replies: dict[str, object] = {}

    def get_result(self, vehicle_id, session_id):
        return self.replies.get(session_id) or super().get_result(vehicle_id, session_id)


@pytest.fixture
def adapter():
    return ScriptedAdapter()


@pytest.fixture
def db(tmp_path):
    return tmp_path / "digital-mechanic.sqlite3"


@pytest.fixture
def client(adapter, db, tmp_path):
    knowledge = KnowledgeStore(tmp_path / "knowledge.sqlite3")
    with TestClient(create_app(adapter=adapter, db_path=db, knowledge=knowledge)) as session:
        yield session


def counts(db):
    with closing(sqlite3.connect(db)) as database:
        return {table: database.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in TABLES}


def preview(client, revision, session=SESSION, result_id=RESULT):
    body = {"result_id": result_id, "expected_preview_revision": revision}
    return client.put(f"{session}/defect-preview", json=body)


def confirm(client, revision, session=SESSION, result_id=RESULT):
    return client.post(f"{session}/defect-requests", json={"result_id": result_id, "preview_revision": revision})


def manifest_page(citation):
    for document in json.loads(DEMO_MANIFEST.read_text())["documents"]:
        if (document["document_id"], document["revision"]) == (
            citation["document_id"], citation["document_revision"]
        ):
            return document, {page["pdf_page"]: page["printed_page"] for page in document["pages"]}
    raise AssertionError(citation)


def test_anomaly_to_confirmed_request(client, db):
    assert counts(db) == dict.fromkeys(TABLES, 0)

    view = client.get(SESSION).json()
    assert (view["state"], view["can_preview"]) == ("anomaly", True)
    assessment = view["assessment"]
    assert assessment["disposition"] == "answer"
    cited = {citation["citation_id"]: citation for citation in assessment["citations"]}
    checks = [claim for claim in assessment["claims"] if claim["kind"] == "check"]
    assert checks and all(claim["citation_ids"] for claim in checks)
    for claim in assessment["claims"]:
        if claim["kind"] != "observation":
            assert [cited[key]["excerpt"] for key in claim["citation_ids"]] == [claim["text"]]

    answer = client.post(f"{SESSION}/questions", json={"result_id": RESULT, "question": QUESTION}).json()
    assert answer["disposition"] == "answer"
    [claim] = answer["claims"]
    [citation] = answer["citations"]
    assert claim["kind"] == "norm" and "0,25–0,30" in claim["text"] and "мм" in claim["text"]
    document, pages = manifest_page(citation)
    assert document["status"] == "approved" and "УЧ-ДВС-А" in document["engine_models"]
    assert (citation["pdf_page"], citation["printed_page"]) == (5, "3")
    assert pages[citation["pdf_page"]] == citation["printed_page"]
    page_text = " ".join(page_lines(DEMO_MANIFEST.parent / document["file"])[citation["pdf_page"] - 1])
    assert "Впускной клапан" in page_text and "0,25–0,30" in page_text

    draft = preview(client, None).json()
    assert draft["preview_revision"] == 1
    assert draft["draft"]["checks"] == [
        {"instruction": claim["text"], "citations": [cited[key] for key in claim["citation_ids"]], "manuals": []}
        for claim in checks
    ]

    created = confirm(client, 1)
    assert created.status_code == 201
    body = DefectRequestView.model_validate_json(created.content, strict=True)
    payload = body.payload
    assert (payload.vehicle_id, payload.session_id, payload.result_id) == ("demo-vehicle-01", "demo-session-002", RESULT)
    assert (payload.source, payload.engine_model, payload.priority) == ("demo", "УЧ-ДВС-А", "priority_review")
    assert created.json()["payload"]["checks"] == draft["draft"]["checks"]
    assert payload.confirmation.preview_revision == 1
    assert client.get(f"/api/defect-requests/{body.request_id}").json() == created.json()
    assert counts(db) == {"diagnostic_snapshots": 1, "defect_previews": 1, "defect_requests": 1}


def rejected(response, status, code):
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)


@pytest.mark.parametrize(
    "number", ["001", "003", "004", "005"], ids=["normal", "check_failed", "quality_fail", "quality_unknown"]
)
def test_unfit_result_gets_no_preview_or_request(client, db, number):
    session, result_id = f"{SESSIONS}/demo-session-{number}", f"demo-result-{number}"
    client.get(session)
    before = counts(db)
    rejected(preview(client, None, session, result_id), 409, "request_not_allowed")
    rejected(confirm(client, 1, session, result_id), 409, "request_not_allowed")
    assert counts(db) == before


def test_foreign_session_is_rejected(client, db):
    client.get(SESSION)
    client.get(f"{SESSIONS}/demo-session-001")
    before = counts(db)
    rejected(preview(client, None, f"{SESSIONS}/demo-session-001"), 409, "stale_result")
    rejected(confirm(client, 1, f"{SESSIONS}/demo-session-001"), 409, "stale_result")
    rejected(preview(client, None, "/api/vehicles/other-vehicle/sessions/demo-session-002"), 404, "not_found")
    rejected(confirm(client, 1, f"{SESSIONS}/demo-session-404"), 404, "not_found")
    assert counts(db) == before


@pytest.mark.parametrize(
    "reply",
    [{"result_id": RESULT}, lambda result: result.model_copy(update={"session_id": "demo-session-001"})],
    ids=["schema", "other_session"],
)
def test_invalid_ml_result_is_rejected(client, adapter, db, reply):
    original = adapter.get_result("demo-vehicle-01", "demo-session-002")
    adapter.replies["demo-session-002"] = reply(original) if callable(reply) else reply
    rejected(client.get(SESSION), 502, "invalid_ml_result")
    rejected(preview(client, None), 502, "invalid_ml_result")
    rejected(confirm(client, 1), 502, "invalid_ml_result")
    assert counts(db) == dict.fromkeys(TABLES, 0)


def test_stale_result_after_new_snapshot(client, adapter, db):
    assert preview(client, None).status_code == 200
    original = adapter.get_result("demo-vehicle-01", "demo-session-002")
    adapter.replies["demo-session-002"] = original.model_copy(update={"result_id": "demo-result-002b"})
    client.get(SESSION)
    before = counts(db)
    rejected(preview(client, 1), 409, "stale_result")
    rejected(confirm(client, 1), 409, "stale_result")
    assert counts(db) == before


def test_stale_preview_revision(client, db):
    assert preview(client, None).status_code == 200
    assert preview(client, 1).status_code == 200
    before = counts(db)
    rejected(preview(client, 1), 409, "stale_preview")
    rejected(confirm(client, 1), 409, "stale_preview")
    rejected(confirm(client, 3), 409, "stale_preview")
    assert counts(db) == before


def test_repeat_and_other_revision_after_confirmation(client, db):
    preview(client, None)
    preview(client, 1)
    first = confirm(client, 2)
    assert first.status_code == 201
    before = counts(db)
    repeated = confirm(client, 2)
    assert (repeated.status_code, repeated.json()) == (200, first.json())
    rejected(confirm(client, 1), 409, "already_confirmed")
    rejected(preview(client, 2), 409, "already_confirmed")
    assert counts(db) == before
