import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from app.diagnostics.adapter import DemoAdapter, DiagnosticUnavailable
from app.main import create_app


VEHICLE = "demo-vehicle-01"
SESSIONS = f"/api/vehicles/{VEHICLE}/sessions"
ANOMALY = f"{SESSIONS}/demo-session-002"


@pytest.fixture(autouse=True)
def knowledge_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGITAL_MECHANIC_KNOWLEDGE_DB", str(tmp_path / "knowledge.sqlite3"))


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(db_path=tmp_path / "snapshots.sqlite3")) as session:
        yield session


def test_demo_vehicle_and_session_catalog(client):
    card = dict.fromkeys(("garage_no", "make", "model", "vehicle_type", "fuel"))
    assert client.get("/api/vehicles").json() == {
        "items": [{"vehicle_id": VEHICLE, "engine_model": "УЧ-ДВС-А", "label": "Учебная машина 01"} | card]
    }
    response = client.get(SESSIONS)
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["session_id"] for item in items] == [f"demo-session-{number:03d}" for number in range(1, 6)]
    assert all(item["checked_at"] is None for item in items)


@pytest.mark.parametrize(
    ("number", "status", "state", "can_preview"),
    [
        (1, "normal", "normal", False),
        (2, "anomaly", "anomaly", True),
        (3, "check_failed", "retry_recording", False),
        (4, "anomaly", "retry_recording", False),
        (5, "anomaly", "review_recording", False),
    ],
)
def test_diagnostic_states(client, number, status, state, can_preview):
    response = client.get(f"{SESSIONS}/demo-session-{number:03d}")
    assert response.status_code == 200
    view = response.json()
    diagnostic = view["diagnostic"]
    assert diagnostic["source"] == "demo"
    assert diagnostic["status"] == status
    assert view["state"] == state
    if state == "anomaly":
        assert view["assessment"]["result_id"] == diagnostic["result_id"]
        assert view["assessment"]["disposition"] == "answer"
    else:
        assert view["assessment"] is None
    assert view["can_preview"] is can_preview
    assert view["message"]
    assert all(diagnostic[field] is None for field in ("anomaly_title", "failure_reason", "checked_at"))
    if state in ("retry_recording", "review_recording"):
        assert diagnostic["observations"] == []
        assert all(diagnostic[field] is None for field in ("anomaly_code", "anomaly_score", "confidence"))
    if state == "anomaly":
        assert diagnostic["observations"]
        assert diagnostic["anomaly_score"] == 0.73


@pytest.mark.parametrize(
    "url",
    [
        "/api/vehicles/unknown/sessions",
        "/api/vehicles/unknown/sessions/demo-session-002",
        f"{SESSIONS}/unknown",
    ],
)
def test_unknown_and_cross_vehicle_sessions_are_hidden(client, url):
    response = client.get(url)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
    assert "diagnostic" not in response.json()


class ControlledAdapter(DemoAdapter):
    def __init__(self, response):
        super().__init__()
        self.response = response

    def get_result(self, vehicle_id, session_id):
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def demo_anomaly():
    return DemoAdapter().get_result(VEHICLE, "demo-session-002").model_dump()


@pytest.mark.parametrize(
    ("data", "status", "code", "retryable"),
    [
        (DiagnosticUnavailable(), 503, "ml_unavailable", True),
        ({}, 502, "invalid_ml_result", False),
        ({**demo_anomaly(), "confidence": 1.2}, 502, "invalid_ml_result", False),
        ({**demo_anomaly(), "status": "check_failed"}, 502, "invalid_ml_result", False),
        ({**demo_anomaly(), "vehicle_id": "other"}, 502, "invalid_ml_result", False),
    ],
)
def test_upstream_error_envelope(tmp_path, data, status, code, retryable):
    with TestClient(create_app(ControlledAdapter(data), tmp_path / "snapshots.sqlite3")) as client:
        response = client.get(ANOMALY)
    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert response.json()["error"]["retryable"] is retryable
    assert "diagnostic" not in response.json()


def test_duplicate_reads_and_new_snapshots_survive_restart(tmp_path):
    path = tmp_path / "snapshots.sqlite3"
    original = demo_anomaly()
    newer = {**original, "result_id": "demo-result-new", "model_version": "demo-2"}
    adapter = ControlledAdapter(original)
    with TestClient(create_app(adapter, path)) as client:
        with ThreadPoolExecutor(max_workers=4) as workers:
            results = list(workers.map(lambda _: client.get(ANOMALY).json(), range(4)))
        assert {view["diagnostic"]["result_id"] for view in results} == {original["result_id"]}
        adapter.response = newer
        assert client.get(ANOMALY).json()["diagnostic"]["result_id"] == newer["result_id"]

    with TestClient(create_app(ControlledAdapter(original), path)) as client:
        assert client.get(ANOMALY).json()["diagnostic"] == newer

    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute(
            "SELECT result_id FROM diagnostic_snapshots ORDER BY sequence"
        ).fetchall() == [(original["result_id"],), (newer["result_id"],)]


def test_mutating_a_previously_seen_result_id_is_rejected(tmp_path):
    original = demo_anomaly()
    adapter = ControlledAdapter(original)
    with TestClient(create_app(adapter, tmp_path / "snapshots.sqlite3")) as client:
        assert client.get(ANOMALY).json()["diagnostic"] == original
        adapter.response = {**original, "anomaly_score": 0.85}
        response = client.get(ANOMALY)
        assert response.status_code == 502
        adapter.response = original
        assert client.get(ANOMALY).json()["diagnostic"] == original


@pytest.mark.parametrize(("method", "path"), [("GET", "/api/unknown"), ("POST", "/api/vehicles/x/unknown/y")])
def test_unknown_api_path_uses_error_envelope(client, method, path):
    response = client.request(method, path)
    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found", "message": "Такого пути API нет.", "retryable": False}}


def test_normal_message_allows_operation(client):
    view = client.get(f"{SESSIONS}/demo-session-001").json()
    assert view["state"] == "normal" and "Эксплуатацию можно продолжать" in view["message"]


def test_health_and_screen_are_served(client):
    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert {check["name"]: check["status"] for check in health["checks"]}["diagnostics"] == "ok"
    assert client.get("/").status_code == 200
