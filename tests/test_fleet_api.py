import json
from datetime import UTC, datetime, timedelta

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.diagnostics.adapter import DemoAdapter, DiagnosticNotFound, DiagnosticUnavailable, InvalidDiagnosticResult
from app.diagnostics.fleet import QUARANTINE_SCORE, RULES
from app.diagnostics.history import CheckHistory, PastRequest, vehicle_history
from app.diagnostics.models import AudioQuality, DiagnosticResult, SessionSummary, VehicleSummary
from app.diagnostics.neurodvs import NeuroDvsAdapter
from app.main import create_app

# Синтетический парк для тестов: идентификаторы и оценки вымышлены.
START = datetime(2026, 10, 1, 9, 30, tzinfo=UTC)
NORMAL = ("normal", 0.1, None)
FAILED = ("check_failed", None, None)


def anomaly(score: float | None, code: str = "F08") -> tuple[str, float | None, str]:
    return "anomaly", score, code


class FakeAdapter:
    """Парк в памяти. Проверка задаётся кортежем `(status, score, code)` или ошибкой."""

    def __init__(self, fleet: dict[str, list[object] | Exception]) -> None:
        self.fleet = fleet
        self.calls = 0

    def list_vehicles(self) -> list[VehicleSummary]:
        return [
            VehicleSummary(vehicle_id=vehicle_id, engine_model="ТЕСТ-ДВС-1", label=f"Машина {vehicle_id}")
            for vehicle_id in self.fleet
        ]

    def list_sessions(self, vehicle_id: str) -> list[SessionSummary]:
        checks = self.fleet.get(vehicle_id, DiagnosticNotFound())
        if isinstance(checks, Exception):
            raise checks
        return [
            SessionSummary(
                session_id=f"{vehicle_id}-{number}",
                label=f"Проверка {number}",
                checked_at=START + timedelta(days=number),
            )
            for number in range(1, len(checks) + 1)
        ]

    def get_result(self, vehicle_id: str, session_id: str) -> object:
        self.calls += 1
        check = self.fleet[vehicle_id][int(session_id.rsplit("-", 1)[1]) - 1]
        if isinstance(check, Exception):
            raise check
        if not isinstance(check, tuple):
            return check
        status, score, code = check
        failed = status == "check_failed"
        return DiagnosticResult(
            schema_version="1.0-draft",
            source="neurodvs",
            result_id=f"result:{session_id}",
            session_id=session_id,
            vehicle_id=vehicle_id,
            engine_model="ТЕСТ-ДВС-1",
            status=status,
            model_version="test-1",
            anomaly_code=code,
            anomaly_score=score,
            confidence=None if failed else 0.8,
            audio_quality=AudioQuality(status="fail" if failed else "pass", reason_code=None),
            observations=[],
            failure_code="TEST_CHECK_FAILED" if failed else None,
        )


FLEET = {
    "READY": [anomaly(0.7), NORMAL],
    "FIRST": [NORMAL, anomaly(0.7)],
    "GROWING": [NORMAL, anomaly(0.6, "F01"), FAILED, anomaly(0.72, "F01")],
    "CRITICAL": [NORMAL, anomaly(QUARANTINE_SCORE, "F03")],
    "FADING": [anomaly(0.8), anomaly(0.7)],
    "RETRY": [NORMAL, anomaly(0.95), FAILED],
}


@pytest.fixture(autouse=True)
def knowledge_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DIGITAL_MECHANIC_KNOWLEDGE_DB", str(tmp_path / "knowledge.sqlite3"))


def serve(tmp_path, adapter) -> TestClient:
    return TestClient(create_app(adapter=adapter, db_path=tmp_path / "snapshots.sqlite3"))


@pytest.fixture
def client(tmp_path):
    with serve(tmp_path, FakeAdapter(FLEET)) as session:
        yield session


def summary_items(client: TestClient) -> dict[str, dict]:
    return {item["vehicle"]["vehicle_id"]: item for item in client.get("/api/fleet/summary").json()["items"]}


def test_groups_and_priority_order(client):
    summary = client.get("/api/fleet/summary").json()
    assert summary["total"] == len(FLEET)
    assert [(group["group"], group["title"], group["count"]) for group in summary["groups"]] == [
        ("quarantine", "Карантин", 2),
        ("attention", "Требует внимания", 3),
        ("no_data", "Нет данных", 0),
        ("ready", "Готово к работе", 1),
    ]
    assert [(item["vehicle"]["vehicle_id"], item["group"], item["rule"]) for item in summary["items"]] == [
        ("CRITICAL", "quarantine", "critical_score"),
        ("GROWING", "quarantine", "growing_anomaly"),
        ("FIRST", "attention", "anomaly"),
        ("FADING", "attention", "anomaly"),
        ("RETRY", "attention", "retry_recording"),
        ("READY", "ready", "normal"),
    ]
    assert [rule["rule"] for rule in summary["rules"]] == [rule.code for rule in RULES]
    critical = summary["items"][0]
    # Карточка машины из #120 добавила необязательные поля (гаражный номер, марка и т.д.), здесь они пустые.
    expected_vehicle = {"vehicle_id": "CRITICAL", "engine_model": "ТЕСТ-ДВС-1", "label": "Машина CRITICAL"}
    assert {key: critical["vehicle"][key] for key in expected_vehicle} == expected_vehicle
    assert all(value is None for key, value in critical["vehicle"].items() if key not in expected_vehicle)
    assert critical["latest"]["session_id"] == "CRITICAL-2"
    assert (critical["latest"]["anomaly_code"], critical["latest"]["anomaly_title"]) == (
        "F03",
        "Перегрев, охлаждающая жидкость в масле",
    )
    assert "0,85" in critical["reason"]
    assert all(item["reason"] for item in summary["items"])


def test_trend_compares_with_previous_usable_check(client):
    items = summary_items(client)
    assert {name: (item["trend"], item["score_change"]) for name, item in items.items()} == {
        "READY": ("falling", -0.6),
        "FIRST": ("rising", 0.6),
        "GROWING": ("rising", 0.12),
        "CRITICAL": ("rising", 0.75),
        "FADING": ("falling", -0.1),
        "RETRY": (None, None),
    }
    assert "на 2 пригодных проверках подряд" in items["GROWING"]["reason"]
    assert "0,12" in items["GROWING"]["reason"]


def test_small_change_is_stable(tmp_path):
    fleet = {"FLAT": [anomaly(0.7), anomaly(0.73)], "ONCE": [NORMAL], "UNSCORED": [anomaly(0.6), anomaly(None)]}
    with serve(tmp_path, FakeAdapter(fleet)) as client:
        items = summary_items(client)
    assert (items["FLAT"]["group"], items["FLAT"]["trend"], items["FLAT"]["score_change"]) == (
        "attention",
        "stable",
        0.03,
    )
    assert (items["ONCE"]["group"], items["ONCE"]["trend"], items["ONCE"]["score_change"]) == ("ready", None, None)
    assert (items["UNSCORED"]["group"], items["UNSCORED"]["rule"], items["UNSCORED"]["trend"]) == (
        "attention",
        "anomaly",
        None,
    )
    assert "оценки anomaly_score нет" in items["UNSCORED"]["reason"]


def test_failed_recording_gives_no_engine_conclusion(client):
    item = summary_items(client)["RETRY"]
    latest = item["latest"]
    assert (item["group"], item["rule"], item["trend"]) == ("attention", "retry_recording", None)
    assert (latest["state"], latest["status"]) == ("retry_recording", "check_failed")
    assert latest["anomaly_code"] is latest["anomaly_title"] is latest["anomaly_score"] is latest["confidence"] is None
    assert item["reason"].startswith("Нужна повторная запись")
    assert "F08" not in item["reason"] and "0,95" not in item["reason"]

    history = client.get("/api/vehicles/GROWING/history").json()
    assert [check["anomaly_score"] for check in history["checks"]] == [0.1, 0.6, None, 0.72]
    assert [check["state"] for check in history["checks"]] == ["normal", "anomaly", "retry_recording", "anomaly"]


def test_unreadable_vehicle_stays_in_summary(tmp_path):
    fleet = {
        "BROKEN": [NORMAL, {"status": "normal"}],
        "MISSING": [anomaly(0.9), DiagnosticNotFound()],
        "FOREIGN": [NORMAL, InvalidDiagnosticResult()],
        "EMPTY": [],
        "LOST": DiagnosticNotFound(),
        "READY": [NORMAL],
    }
    with serve(tmp_path, FakeAdapter(fleet)) as client:
        response = client.get("/api/fleet/summary")
        history = client.get("/api/vehicles/BROKEN/history").json()
    assert response.status_code == 200
    summary = response.json()
    assert {group["group"]: group["count"] for group in summary["groups"]} == {
        "quarantine": 0,
        "attention": 0,
        "no_data": 5,
        "ready": 1,
    }
    items = {item["vehicle"]["vehicle_id"]: item for item in summary["items"]}
    assert {name: item["rule"] for name, item in items.items()} == {
        "BROKEN": "no_result",
        "MISSING": "no_result",
        "FOREIGN": "no_result",
        "EMPTY": "no_checks",
        "LOST": "no_checks",
        "READY": "normal",
    }
    assert items["BROKEN"]["latest"]["error"] == "invalid_ml_result"
    assert items["MISSING"]["latest"]["error"] == "not_found"
    assert "BROKEN-2" in items["BROKEN"]["reason"]
    assert items["EMPTY"]["latest"] is None
    assert items["MISSING"]["trend"] is None
    assert [(check["state"], check["error"]) for check in history["checks"]] == [
        ("normal", None),
        (None, "invalid_ml_result"),
    ]


def test_unavailable_ml_is_reported_as_a_whole(tmp_path):
    fleet = {"READY": [NORMAL], "DOWN": [NORMAL, DiagnosticUnavailable()]}
    with serve(tmp_path, FakeAdapter(fleet)) as client:
        for path in ("/api/fleet/summary", "/api/vehicles/DOWN/history"):
            response = client.get(path)
            assert response.status_code == 503
            error = response.json()["error"]
            assert (error["code"], error["retryable"]) == ("ml_unavailable", True)


def test_history_is_chronological_with_memory(client):
    response = client.get("/api/vehicles/GROWING/history")
    assert response.status_code == 200
    history = response.json()
    assert history["vehicle"]["vehicle_id"] == "GROWING"
    assert [check["session_id"] for check in history["checks"]] == [f"GROWING-{number}" for number in range(1, 5)]
    dates = [check["checked_at"] for check in history["checks"]]
    assert dates == sorted(dates) and dates[0] == "2026-10-02T09:30:00Z"
    assert history["checks"][-1] == {
        "session_id": "GROWING-4",
        "label": "Проверка 4",
        "checked_at": "2026-10-05T09:30:00Z",
        "state": "anomaly",
        "status": "anomaly",
        "anomaly_code": "F01",
        "anomaly_title": "Клапанный механизм",
        "anomaly_score": 0.72,
        "confidence": 0.8,
        "audio_quality": {"status": "pass", "reason_code": None},
        "error": None,
    }
    memory = history["memory"]
    assert memory["summary"]
    assert {key: value for key, value in memory.items() if key != "summary"} == {
        "repeated_code": "F01",
        "anomaly_streak": 2,
        "score_trend": "rising",
        "score_change": 0.12,
        "failed_recordings_in_a_row": 0,
        "requests_total": 0,
    }
    assert history["requests"] == []

    retry = client.get("/api/vehicles/RETRY/history").json()["memory"]
    assert (retry["failed_recordings_in_a_row"], retry["repeated_code"], retry["anomaly_streak"]) == (1, None, 1)
    first = client.get("/api/vehicles/FIRST/history").json()["memory"]
    assert (first["repeated_code"], first["anomaly_streak"], first["score_trend"]) == (None, 1, "rising")


def test_unknown_vehicle_is_not_found(client):
    response = client.get("/api/vehicles/UNKNOWN/history")
    assert response.status_code == 404
    assert response.json() == {
        "error": {"code": "not_found", "message": "Машина или сессия не найдена.", "retryable": False}
    }


def test_history_function_takes_requests_from_provider():
    past = PastRequest(request_id="REQ-1", session_id="GROWING-2", summary="Вымышленная заявка")
    asked = []

    def requests(vehicle_id: str) -> list[PastRequest]:
        asked.append(vehicle_id)
        return [past]

    history = vehicle_history(CheckHistory(FakeAdapter(FLEET)), "GROWING", requests)
    assert asked == ["GROWING"]
    assert history.requests == [past]
    assert history.memory.requests_total == 1
    assert "Заявок по машине: 1." in history.memory.summary
    with pytest.raises(DiagnosticNotFound):
        vehicle_history(CheckHistory(FakeAdapter(FLEET)), "UNKNOWN", requests)


def test_checks_are_cached_for_a_short_time():
    adapter = FakeAdapter(FLEET)
    now = [0.0]
    history = CheckHistory(adapter, ttl=30, clock=lambda: now[0])
    total = sum(len(checks) for checks in FLEET.values())
    for vehicle in history.vehicles():
        history.checks(vehicle.vehicle_id)
    assert adapter.calls == total
    now[0] = 29.0
    assert vehicle_history(history, "GROWING").checks[-1].anomaly_score == 0.72
    assert adapter.calls == total
    now[0] = 30.0
    history.checks("GROWING")
    assert adapter.calls == total + len(FLEET["GROWING"])


def test_unavailable_ml_is_not_cached():
    fleet = {"DOWN": [NORMAL, DiagnosticUnavailable()]}
    history = CheckHistory(FakeAdapter(fleet))
    with pytest.raises(DiagnosticUnavailable):
        history.checks("DOWN")
    fleet["DOWN"][1] = NORMAL
    assert [check.state for check in history.checks("DOWN")] == ["normal", "normal"]


def test_neurodvs_history_has_check_time_and_fault_title(tmp_path):
    sessions = {
        "T-1": {"status": "normal", "anomaly_type": None, "anomaly_title": None, "anomaly_score": 0.05},
        "T-2": {
            "status": "anomaly",
            "anomaly_type": "F08",
            "anomaly_title": "Вымышленное название",
            "anomaly_score": 0.76,
        },
    }
    catalog = {
        "vehicles": [
            {
                "vehicle_id": "TEST001",
                "garage_no": "Т-1",
                "make": "Марка",
                "model": "Марка-100",
                "engine_model": "ТЕСТ-ДВС-1",
                "sessions": [
                    {"session_id": session_id, "checked_at": f"2026-10-0{number}T09:30:00+03:00"}
                    for number, session_id in enumerate(sessions, 1)
                ],
            }
        ]
    }
    path = tmp_path / "vehicles.json"
    path.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")

    def answer(request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        fields = {
            "confidence": 0.73,
            "signal_quality": "good",
            "description": "Вымышленный текст",
            "model_version": "mock-v1",
        }
        return httpx2.Response(200, json=body | fields | sessions[body["session_id"]])

    adapter = NeuroDvsAdapter("http://ml.test", path, transport=httpx2.MockTransport(answer))
    with serve(tmp_path, adapter) as client:
        checks = client.get("/api/vehicles/TEST001/history").json()["checks"]
        listed = client.get("/api/vehicles/TEST001/sessions").json()["items"]
    assert [(check["session_id"], check["checked_at"]) for check in checks] == [
        ("T-1", "2026-10-01T09:30:00+03:00"),
        ("T-2", "2026-10-02T09:30:00+03:00"),
    ]
    assert checks[1]["label"] == "02.10.2026 09:30 · T-2"
    assert (checks[1]["anomaly_code"], checks[1]["anomaly_title"]) == ("F08", "Дизельная топливоподача")
    # Время проверки в списке сессий отдаётся с #120.
    assert listed[0] == {"session_id": "T-1", "label": "01.10.2026 09:30 · T-1", "checked_at": "2026-10-01T09:30:00+03:00"}


def test_edge_fleets_do_not_break_summary(tmp_path):
    fleet = {"ALL_FAILED": [FAILED, FAILED, FAILED], "SINGLE": [anomaly(0.5)], "SINGLE_CRITICAL": [anomaly(0.9)]}
    with serve(tmp_path, FakeAdapter(fleet)) as client:
        items = summary_items(client)
        memory = client.get("/api/vehicles/ALL_FAILED/history").json()["memory"]
    assert {name: (item["group"], item["rule"], item["trend"]) for name, item in items.items()} == {
        "SINGLE_CRITICAL": ("quarantine", "critical_score", None),
        "SINGLE": ("attention", "anomaly", None),
        "ALL_FAILED": ("attention", "retry_recording", None),
    }
    assert "Непригодных записей подряд: 3." in items["ALL_FAILED"]["reason"]
    assert "отклонение" not in items["ALL_FAILED"]["reason"]
    assert (memory["failed_recordings_in_a_row"], memory["anomaly_streak"], memory["score_trend"]) == (3, 0, None)

    with serve(tmp_path, FakeAdapter({})) as client:
        summary = client.get("/api/fleet/summary").json()
    assert (summary["total"], summary["items"]) == (0, [])
    assert all(group["count"] == 0 for group in summary["groups"])


def test_demo_adapter_history_and_unconfirmed_quality(tmp_path):
    with serve(tmp_path, DemoAdapter()) as client:
        summary = client.get("/api/fleet/summary").json()
        history = client.get("/api/vehicles/demo-vehicle-01/history").json()
    (item,) = summary["items"]
    assert (item["group"], item["rule"], item["latest"]["state"]) == (
        "attention",
        "retry_recording",
        "review_recording",
    )
    assert item["reason"].startswith("Нужна повторная запись: качество последней записи не подтверждено")
    assert [check["anomaly_score"] for check in history["checks"]] == [0.07, 0.73, None, None, None]
    assert {check["checked_at"] for check in history["checks"]} == {None}


def test_hanging_ml_fails_on_first_check(tmp_path):
    catalog = {
        "vehicles": [
            {
                "vehicle_id": f"TEST00{number}",
                "garage_no": None,
                "make": "Марка",
                "model": None,
                "engine_model": "ТЕСТ-ДВС-1",
                "sessions": [{"session_id": f"T-{number}-1", "checked_at": "2026-10-01T09:30:00+03:00"}],
            }
            for number in range(1, 4)
        ]
    }
    path = tmp_path / "vehicles.json"
    path.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
    asked = []

    def hang(request: httpx2.Request) -> httpx2.Response:
        asked.append(request)
        raise httpx2.ReadTimeout("timeout", request=request)

    adapter = NeuroDvsAdapter("http://ml.test", path, transport=httpx2.MockTransport(hang))
    with serve(tmp_path, adapter) as client:
        response = client.get("/api/fleet/summary")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ml_unavailable"
    assert len(asked) == 1
