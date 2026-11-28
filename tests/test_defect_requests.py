import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.diagnostics.assessment import abstaining_assessor
from app.main import create_app
from test_defect_preview import RESULT, SESSIONS, SwitchingAdapter, error_code, put, sourced_assessor


REQUESTS = f"{SESSIONS}/demo-session-002/defect-requests"
SCHEMA_FIELDS = [
    "schema_version", "kind", "request_id", "source", "vehicle_id", "session_id",
    "result_id", "engine_model", "model_version", "summary", "priority", "checks", "spare_parts", "confirmation",
]


@pytest.fixture(autouse=True)
def knowledge_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGITAL_MECHANIC_KNOWLEDGE_DB", str(tmp_path / "knowledge.sqlite3"))


@pytest.fixture
def path(tmp_path):
    return tmp_path / "snapshots.sqlite3"


@pytest.fixture
def client(path):
    with TestClient(create_app(db_path=path, assessor=sourced_assessor)) as session:
        yield session


def confirm(client, revision, url=REQUESTS, result_id=RESULT):
    return client.post(url, json={"result_id": result_id, "preview_revision": revision})


def stored(path):
    with closing(sqlite3.connect(path)) as database:
        return database.execute(
            "SELECT request_id, fleet_id, result_id, preview_revision FROM defect_requests"
        ).fetchall()


def test_confirmation_saves_server_payload(client, path):
    put(client, None)
    draft = put(client, 1, comment="Стук на холостых.").json()["draft"]
    before = datetime.now(UTC).replace(microsecond=0)
    response = confirm(client, 2)
    assert response.status_code == 201
    body = response.json()
    assert body["delivery_status"] == "local"
    assert (body["ticket_id"], body["delivery_retry"]) == (None, "none")
    assert body["delivery_message"] == "Заявка сохранена в приложении, в ТОиР не передавалась."
    payload = body["payload"]
    assert list(payload) == SCHEMA_FIELDS
    assert payload["request_id"] == body["request_id"]
    assert payload["kind"] == "defect_inspection"
    assert payload["result_id"] == RESULT
    assert {key: payload[key] for key in draft} == draft
    confirmation = payload["confirmation"]
    assert confirmation["actor_id"] == "demo-mechanic-01"
    assert confirmation["preview_revision"] == 2
    confirmed_at = datetime.fromisoformat(confirmation["confirmed_at"])
    assert before <= confirmed_at <= datetime.now(UTC) + timedelta(seconds=1)
    assert stored(path) == [(body["request_id"], "demo-fleet", RESULT, 2)]
    assert client.get(f"/api/defect-requests/{body['request_id']}").json() == body


def test_repeat_returns_original_after_restart(client, path):
    put(client, None)
    original = confirm(client, 1).json()
    repeated = confirm(client, 1)
    assert repeated.status_code == 200
    assert repeated.json() == original
    with TestClient(create_app(db_path=path, assessor=sourced_assessor)) as restarted:
        assert confirm(restarted, 1).json() == original
        assert restarted.get(f"/api/defect-requests/{original['request_id']}").json() == original
    with closing(sqlite3.connect(path)) as database:
        (payload,) = database.execute("SELECT payload FROM defect_requests").fetchone()
    assert json.loads(payload) == original["payload"]
    assert len(stored(path)) == 1


def test_parallel_confirmations_create_one_request(client, path):
    put(client, None)
    with ThreadPoolExecutor(max_workers=8) as workers:
        responses = list(workers.map(lambda _: confirm(client, 1), range(8)))
    assert sorted(response.status_code for response in responses) == [200] * 7 + [201]
    assert len({response.json()["request_id"] for response in responses}) == 1
    assert len(stored(path)) == 1


def test_other_revision_after_confirmation_is_rejected(client, path):
    put(client, None)
    put(client, 1)
    assert confirm(client, 2).status_code == 201
    for response in (confirm(client, 1), confirm(client, 3), put(client, 2)):
        assert response.status_code == 409
        assert error_code(response) == "already_confirmed"
    assert len(stored(path)) == 1


@pytest.mark.parametrize(("revisions", "confirmed"), [([], 1), ([None], 2), ([None, 1], 1), ([None], 0)])
def test_unknown_or_old_preview_is_stale(client, path, revisions, confirmed):
    for expected in revisions:
        put(client, expected)
    response = confirm(client, confirmed)
    if confirmed < 1:
        assert response.status_code == 422
    else:
        assert response.status_code == 409
        assert error_code(response) == "stale_preview"
    assert stored(path) == []


def test_new_snapshot_makes_confirmation_stale(path):
    adapter = SwitchingAdapter()
    with TestClient(create_app(adapter, path, sourced_assessor)) as client:
        put(client, None)
        adapter.result_id = "demo-result-002-new"
        response = confirm(client, 1)
        assert response.status_code == 409
        assert error_code(response) == "stale_result"
        assert stored(path) == []

        adapter.result_id = RESULT
        original = confirm(client, 1).json()
        adapter.result_id = "demo-result-002-newer"
        assert confirm(client, 1).json() == original
        response = confirm(client, 1, url=f"{SESSIONS}/demo-session-001/defect-requests")
        assert error_code(response) == "stale_result"


@pytest.mark.parametrize("number", [1, 3, 4, 5])
def test_no_request_without_usable_anomaly(client, path, number):
    url = f"{SESSIONS}/demo-session-{number:03d}/defect-requests"
    response = confirm(client, 1, url, f"demo-result-{number:03d}")
    assert response.status_code == 409
    assert error_code(response) == "request_not_allowed"
    with closing(sqlite3.connect(path)) as database:
        assert database.execute("SELECT COUNT(*) FROM defect_previews").fetchone() == (0,)
    assert stored(path) == []


def test_manual_assessment_request_without_sources(path):
    with TestClient(create_app(db_path=path, assessor=abstaining_assessor)) as client:
        put(client, None)
        payload = confirm(client, 1).json()["payload"]
    [work] = payload["checks"]
    assert work["citations"] == [] and "Ссылки на раздел руководства нет" in work["instruction"]
    assert [manual["document_id"] for manual in work["manuals"]] == ["demo-manual-a", "demo-scan-a"]
    assert payload["priority"] == "manual_assessment"


@pytest.mark.parametrize(
    "extra", [{"actor_id": "someone"}, {"confirmed_at": "2020-01-01T00:00:00Z"}, {"request_id": "chosen"}]
)
def test_client_cannot_set_server_fields(client, path, extra):
    put(client, None)
    response = client.post(REQUESTS, json={"result_id": RESULT, "preview_revision": 1, **extra})
    assert response.status_code == 422
    assert error_code(response) == "invalid_input"
    assert stored(path) == []


def test_unknown_request_and_session(client):
    response = client.get("/api/defect-requests/unknown")
    assert response.status_code == 404
    assert error_code(response) == "not_found"
    assert confirm(client, 1, f"{SESSIONS}/unknown/defect-requests").status_code == 404


def test_confirmed_request_is_immutable(client, path):
    put(client, None)
    confirm(client, 1)
    with closing(sqlite3.connect(path)) as database, pytest.raises(sqlite3.IntegrityError):
        database.execute("UPDATE defect_requests SET payload = '{}'")


def test_confirmed_request_appears_in_vehicle_history(client):
    history = "/api/vehicles/demo-vehicle-01/history"
    assert client.get(history).json()["requests"] == []
    put(client, None)
    body = confirm(client, 1).json()
    shown = client.get(history).json()
    assert [(item["request_id"], item["session_id"]) for item in shown["requests"]] == [
        (body["request_id"], "demo-session-002")
    ]
    assert shown["memory"]["requests_total"] == 1 and "Заявок по машине: 1." in shown["memory"]["summary"]
