import sqlite3
import time
from contextlib import closing

import httpx2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import health
from app.api.health import health_router
from app.knowledge.registry import KnowledgeStore
from app.main import DEMO_MANIFEST, create_app
from app.storage.snapshots import SnapshotStore

ML = "http://ml.test"
TOIR = "http://toir.test"
SECRET = "sk-test-SECRET-0042"
CREDENTIALED_ML = "http://mechanic:p4ssw0rd@ml.internal.test:8001"


class NeuroDvs:
    """Адаптер не в учебном режиме: проба идёт в MOCK_ML_URL."""


@pytest.fixture(scope="module")
def manuals(tmp_path_factory):
    store = KnowledgeStore(tmp_path_factory.mktemp("knowledge") / "knowledge.sqlite3")
    store.initialize()
    store.import_manifest(DEMO_MANIFEST)
    return store


@pytest.fixture
def snapshots(tmp_path):
    store = SnapshotStore(tmp_path / "snapshots.sqlite3")
    store.initialize()
    return store


def services(ml=None, toir=None):
    def handle(request: httpx2.Request) -> httpx2.Response:
        assert request.method == "GET" and request.url.path == "/health"
        answer = {"ml.test": ml, "toir.test": toir}.get(request.url.host)
        if answer is None:
            return httpx2.Response(200, json={"status": "ok"})
        return answer(request)

    return httpx2.MockTransport(handle)


def refuse(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ConnectError(f"Connection refused to {request.url}", request=request)


def stall(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ReadTimeout(f"Timed out reading {request.url}", request=request)


def check(env=None, transport=None, knowledge=None, store=None, adapter=None):
    env = {"MOCK_ML_URL": ML, "MOCK_TOIR_URL": TOIR} | (env or {})
    application = FastAPI()
    application.include_router(health_router(adapter or NeuroDvs(), store, knowledge, env, transport))
    response = TestClient(application).get("/api/health")
    body = response.json()
    return response.status_code, body, {item["name"]: item for item in body["checks"]}


def test_demo_application_is_ready(tmp_path, monkeypatch):
    for name in ("MOCK_ML_URL", "MOCK_TOIR_URL", "APP_VERSION", *health.LLM_VARIABLES):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DIGITAL_MECHANIC_KNOWLEDGE_DB", str(tmp_path / "knowledge.sqlite3"))
    with TestClient(create_app(db_path=tmp_path / "snapshots.sqlite3")) as client:
        response = client.get("/api/health")
    body = response.json()
    checks = {item["name"]: item for item in body["checks"]}
    assert response.status_code == 200
    assert (body["status"], body["version"]) == ("ok", "dev")
    assert list(checks) == ["storage", "diagnostics", "knowledge", "toir", "llm"]
    assert checks["storage"]["status"] == "ok"
    assert checks["diagnostics"] == checks["diagnostics"] | {
        "status": "ok", "detail": "Режим: учебные данные. Учебный адаптер всегда готов."
    }
    assert checks["knowledge"]["status"] == "ok"
    assert "УЧ-ДВС-А" in checks["knowledge"]["detail"]
    assert checks["toir"] == checks["toir"] | {"status": "not_configured", "detail": "ТОиР не настроен."}
    assert checks["llm"]["status"] == "not_configured"
    assert all(isinstance(item["latency_ms"], int) and item["latency_ms"] >= 0 for item in body["checks"])


def test_neurodvs_ready_with_llm(manuals, snapshots):
    env = {"APP_VERSION": "1.2.3"} | {name: "x" for name in health.LLM_VARIABLES}
    status, body, checks = check(env, services(), manuals, snapshots)
    assert (status, body["status"], body["version"]) == (200, "ok", "1.2.3")
    assert checks["diagnostics"]["detail"] == "Режим: НейроДВС: сервис отвечает."
    assert checks["toir"]["status"] == checks["llm"]["status"] == "ok"
    assert checks["llm"]["detail"] == "Модель настроена."


def test_ml_down_degrades(manuals, snapshots):
    status, body, checks = check(transport=services(ml=refuse), knowledge=manuals, store=snapshots)
    assert (status, body["status"]) == (200, "degraded")
    assert checks["diagnostics"] == checks["diagnostics"] | {
        "status": "fail", "detail": "Режим: НейроДВС: нет соединения (ConnectError)."
    }
    assert checks["toir"]["status"] == checks["storage"]["status"] == "ok"


def test_ml_error_code_degrades(manuals, snapshots):
    transport = services(ml=lambda _: httpx2.Response(503, json={"detail": "down"}))
    status, body, checks = check(transport=transport, knowledge=manuals, store=snapshots)
    assert (status, body["status"], checks["diagnostics"]["detail"]) == (
        200, "degraded", "Режим: НейроДВС: сервис ответил кодом 503."
    )


def test_neurodvs_without_url_fails_diagnostics(manuals, snapshots):
    _, body, checks = check({"MOCK_ML_URL": ""}, services(), manuals, snapshots)
    assert body["status"] == "degraded"
    assert checks["diagnostics"]["detail"] == "Режим: НейроДВС, но MOCK_ML_URL не задан."


def test_toir_timeout_is_delay(manuals, snapshots):
    status, body, checks = check(transport=services(toir=stall), knowledge=manuals, store=snapshots)
    assert (status, body["status"]) == (200, "degraded")
    assert checks["toir"] == checks["toir"] | {"status": "slow", "detail": "ТОиР: нет ответа за 2 с."}
    assert checks["diagnostics"]["status"] == "ok"


def test_slow_toir_answer_is_delay(manuals, snapshots, monkeypatch):
    monkeypatch.setattr(health, "SLOW_SECONDS", 0.01)

    def late(_: httpx2.Request) -> httpx2.Response:
        time.sleep(0.05)
        return httpx2.Response(200, json={"status": "ok"})

    _, body, checks = check(transport=services(toir=late), knowledge=manuals, store=snapshots)
    assert body["status"] == "degraded"
    assert checks["toir"]["status"] == "slow"
    assert checks["toir"]["latency_ms"] >= 50


def test_hung_probe_is_cut_by_timeout(manuals, snapshots, monkeypatch):
    monkeypatch.setattr(health, "llm_outcome", lambda _: time.sleep(0.5) or ("ok", ""))
    monkeypatch.setattr(health, "PROBE_TIMEOUT", 0.05)
    _, body, checks = check(transport=services(), knowledge=manuals, store=snapshots)
    assert checks["llm"]["latency_ms"] < 400
    assert body["status"] == "degraded"
    assert checks["llm"] == checks["llm"] | {"status": "slow", "detail": "Нет ответа за 0.05 с."}


def test_missing_knowledge_base_degrades(tmp_path, snapshots):
    status, body, checks = check(
        transport=services(), knowledge=KnowledgeStore(tmp_path / "absent.sqlite3"), store=snapshots
    )
    assert (status, body["status"]) == (200, "degraded")
    assert checks["knowledge"] == checks["knowledge"] | {"status": "fail", "detail": "Файл базы руководств не найден."}
    assert not (tmp_path / "absent.sqlite3").exists()


def test_empty_knowledge_base_degrades(tmp_path, snapshots):
    empty = KnowledgeStore(tmp_path / "empty.sqlite3")
    empty.initialize()
    _, body, checks = check(transport=services(), knowledge=empty, store=snapshots)
    assert body["status"] == "degraded"
    assert checks["knowledge"]["detail"] == "Документов: 0, утверждённых редакций нет."


def test_storage_failure_makes_application_unavailable(tmp_path, manuals):
    status, body, checks = check(
        transport=services(), knowledge=manuals, store=SnapshotStore(tmp_path / "absent" / "snapshots.sqlite3")
    )
    assert (status, body["status"]) == (503, "unavailable")
    assert checks["storage"] == checks["storage"] | {"status": "fail", "detail": "Файл базы снимков не найден."}
    assert not (tmp_path / "absent").exists()


def test_read_only_storage_directory_makes_application_unavailable(tmp_path, manuals):
    store = SnapshotStore(tmp_path / "readonly" / "snapshots.sqlite3")
    store.initialize()
    store.path.parent.chmod(0o555)
    try:
        status, body, checks = check(transport=services(), knowledge=manuals, store=store)
    finally:
        store.path.parent.chmod(0o755)
    assert (status, body["status"], checks["storage"]["status"]) == (503, "unavailable", "fail")
    assert checks["storage"]["detail"] == "Проверка завершилась ошибкой OperationalError."


def test_storage_probe_leaves_no_rows(manuals, snapshots):
    for _ in range(2):
        assert check(transport=services(), knowledge=manuals, store=snapshots)[1]["status"] == "ok"
    with closing(sqlite3.connect(snapshots.path)) as database:
        assert database.execute("SELECT COUNT(*) FROM diagnostic_snapshots").fetchone() == (0,)


def test_all_probes_failing_still_answers(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "llm_outcome", lambda _: 1 / 0)
    status, body, checks = check(
        transport=httpx2.MockTransport(refuse),
        knowledge=KnowledgeStore(tmp_path / "absent.sqlite3"),
        store=SnapshotStore(tmp_path / "absent.sqlite3"),
    )
    assert (status, body["status"]) == (503, "unavailable")
    assert {item["status"] for item in checks.values()} == {"fail"}


def test_failing_probe_does_not_break_route(manuals, snapshots, monkeypatch):
    def explode(_):
        raise RuntimeError(f"{SECRET} /home/someone/secret.sqlite3")

    monkeypatch.setattr(health, "knowledge_outcome", explode)
    status, body, checks = check(transport=services(), knowledge=manuals, store=snapshots)
    assert (status, body["status"]) == (200, "degraded")
    assert checks["knowledge"] == checks["knowledge"] | {
        "status": "fail", "detail": "Проверка завершилась ошибкой RuntimeError."
    }
    assert len(checks) == 5


def test_response_has_no_secrets(manuals, snapshots):
    env = {
        "MOCK_ML_URL": CREDENTIALED_ML,
        "MOCK_TOIR_URL": "http://admin:t0irpass@toir.internal.test",
        "DIGITAL_MECHANIC_LLM_BASE_URL": "https://llm.internal.test/v1",
        "DIGITAL_MECHANIC_LLM_API_KEY": SECRET,
        "DIGITAL_MECHANIC_LLM_MODEL": "secret-model-name",
    }
    _, body, _ = check(env, httpx2.MockTransport(refuse), manuals, snapshots)
    text = str(body)
    assert body["status"] == "degraded"
    leaks = (SECRET, "p4ssw0rd", "t0irpass", "mechanic", "internal.test", "secret-model-name", "/home")
    for leak in (*leaks, str(snapshots.path.parent)):
        assert leak not in text


def test_llm_outcome_knows_anthropic_provider():
    from app.api.health import llm_outcome

    ready = llm_outcome({"DIGITAL_MECHANIC_LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "test-key"})
    assert ready == ("ok", "Модель настроена: claude-sonnet-5-5 (Anthropic).")
    named = llm_outcome({"DIGITAL_MECHANIC_LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k",
                         "DIGITAL_MECHANIC_LLM_MODEL": "claude-opus-5-5"})
    assert named[0] == "ok" and "claude-opus-5-5" in named[1]
    no_key = llm_outcome({"DIGITAL_MECHANIC_LLM_PROVIDER": "anthropic"})
    assert no_key[0] == "not_configured" and "ANTHROPIC_API_KEY" in no_key[1]
    assert llm_outcome({})[0] == "not_configured"
