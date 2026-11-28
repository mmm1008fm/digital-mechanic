import asyncio
import os
import sqlite3
import time
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx2
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from app.diagnostics.adapter import DemoAdapter, DiagnosticAdapter
from app.knowledge.registry import KnowledgeStore
from app.storage.snapshots import SnapshotStore

CheckStatus = Literal["ok", "slow", "not_configured", "fail"]
HealthStatus = Literal["ok", "degraded", "unavailable"]
Outcome = tuple[CheckStatus, str]
PROBE_TIMEOUT = 1.5
HTTP_TIMEOUT = 2.0
HTTP_PROBE_TIMEOUT = HTTP_TIMEOUT + 0.5
SLOW_SECONDS = 1.0
LLM_VARIABLES = tuple(f"DIGITAL_MECHANIC_LLM_{key}" for key in ("BASE_URL", "API_KEY", "MODEL"))


class Check(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    status: CheckStatus
    detail: str
    latency_ms: int


class Health(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: HealthStatus
    version: str
    checks: list[Check]


@dataclass(frozen=True)
class Probe:
    """Проба отвечает статусом и короткой причиной без адресов, путей и ключей."""

    name: str
    run: Callable[[], Outcome]
    critical: bool = False
    timeout: float | None = None


def open_existing(path: Path, mode: str) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True, timeout=1, isolation_level=None)


def storage_outcome(store: SnapshotStore) -> Outcome:
    if not store.path.is_file():
        return "fail", "Файл базы снимков не найден."
    with closing(open_existing(store.path, "rw")) as database:
        database.execute("SELECT COUNT(*) FROM diagnostic_snapshots").fetchone()
        database.execute("BEGIN IMMEDIATE")
        try:
            database.execute(
                "INSERT INTO diagnostic_snapshots (result_id, vehicle_id, session_id, payload) "
                "VALUES ('health-probe', '', '', '')"
            )
        finally:
            database.execute("ROLLBACK")
    return "ok", "База снимков доступна на чтение и запись."


def knowledge_outcome(knowledge: KnowledgeStore) -> Outcome:
    if not knowledge.path.is_file():
        return "fail", "Файл базы руководств не найден."
    with closing(open_existing(knowledge.path, "ro")) as database:
        documents = database.execute("SELECT COUNT(DISTINCT document_id) FROM documents").fetchone()[0]
        models = [
            row[0]
            for row in database.execute(
                """
                SELECT DISTINCT m.engine_model FROM document_models m
                JOIN documents d ON d.document_id = m.document_id AND d.revision = m.revision
                WHERE d.status = 'approved' ORDER BY m.engine_model
                """
            )
        ]
    if not models:
        return "fail", f"Документов: {documents}, утверждённых редакций нет."
    return "ok", f"Документов: {documents}. Утверждённые руководства для моделей: {', '.join(models)}."


def service_outcome(title: str, url: str | None, client: httpx2.Client, missing: Outcome) -> Outcome:
    if not url:
        return missing
    started = time.monotonic()
    try:
        response = client.get(f"{url.rstrip('/')}/health")
    except httpx2.TimeoutException:
        return "slow", f"{title}: нет ответа за {HTTP_TIMEOUT:g} с."
    except httpx2.HTTPError as error:
        return "fail", f"{title}: нет соединения ({type(error).__name__})."
    if response.status_code != 200:
        return "fail", f"{title}: сервис ответил кодом {response.status_code}."
    if time.monotonic() - started > SLOW_SECONDS:
        return "slow", f"{title}: сервис отвечает дольше {SLOW_SECONDS:g} с."
    return "ok", f"{title}: сервис отвечает."


def diagnostics_outcome(
    adapter: DiagnosticAdapter, env: Mapping[str, str], client: httpx2.Client
) -> Outcome:
    if isinstance(adapter, DemoAdapter):
        return "ok", "Режим: учебные данные. Учебный адаптер всегда готов."
    return service_outcome(
        "Режим: НейроДВС", env.get("MOCK_ML_URL"), client, ("fail", "Режим: НейроДВС, но MOCK_ML_URL не задан.")
    )


def toir_outcome(env: Mapping[str, str], client: httpx2.Client) -> Outcome:
    return service_outcome("ТОиР", env.get("MOCK_TOIR_URL"), client, ("not_configured", "ТОиР не настроен."))


def llm_outcome(env: Mapping[str, str]) -> Outcome:
    # Чат подключается двумя способами (app/agent/settings.py): Anthropic по ключу или любая модель с OpenAI-совместимым API.
    from app.agent.settings import DEFAULT_ANTHROPIC_MODEL, provider_from_env

    if provider_from_env(env) == "anthropic":
        name = env.get("DIGITAL_MECHANIC_LLM_MODEL", "").strip() or DEFAULT_ANTHROPIC_MODEL
        if env.get("ANTHROPIC_API_KEY", "").strip():
            return "ok", f"Модель настроена: {name} (Anthropic)."
        return "not_configured", f"Выбрана модель {name} (Anthropic), но ключ ANTHROPIC_API_KEY не задан."
    missing = [name for name in LLM_VARIABLES if not env.get(name, "").strip()]
    if missing:
        return "not_configured", f"Модель не настроена: нет {', '.join(missing)}."
    return "ok", "Модель настроена."


def health_probes(
    adapter: DiagnosticAdapter,
    store: SnapshotStore,
    knowledge: KnowledgeStore,
    env: Mapping[str, str],
    client: httpx2.Client,
) -> list[Probe]:
    return [
        Probe("storage", lambda: storage_outcome(store), critical=True),
        Probe("diagnostics", lambda: diagnostics_outcome(adapter, env, client), timeout=HTTP_PROBE_TIMEOUT),
        Probe("knowledge", lambda: knowledge_outcome(knowledge)),
        Probe("toir", lambda: toir_outcome(env, client), timeout=HTTP_PROBE_TIMEOUT),
        Probe("llm", lambda: llm_outcome(env)),
    ]


async def run_probe(probe: Probe) -> Check:
    timeout = probe.timeout or PROBE_TIMEOUT
    started = time.monotonic()
    try:
        status, detail = await asyncio.wait_for(asyncio.to_thread(probe.run), timeout)
    except TimeoutError:
        status, detail = "slow", f"Нет ответа за {timeout:g} с."
    except Exception as error:
        status, detail = "fail", f"Проверка завершилась ошибкой {type(error).__name__}."
    latency_ms = round((time.monotonic() - started) * 1000)
    return Check(name=probe.name, status=status, detail=detail, latency_ms=latency_ms)


def overall(probes: list[Probe], checks: list[Check]) -> HealthStatus:
    if any(probe.critical and check.status != "ok" for probe, check in zip(probes, checks)):
        return "unavailable"
    if any(check.status in ("slow", "fail") for check in checks):
        return "degraded"
    return "ok"


def health_router(
    adapter: DiagnosticAdapter,
    store: SnapshotStore,
    knowledge: KnowledgeStore,
    env: Mapping[str, str] = os.environ,
    transport: httpx2.BaseTransport | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/health", tags=["Эксплуатация"])
    client = httpx2.Client(timeout=HTTP_TIMEOUT, transport=transport)

    @router.get("", response_model=Health, responses={503: {"model": Health}})
    async def health() -> JSONResponse:
        probes = health_probes(adapter, store, knowledge, env, client)
        checks = list(await asyncio.gather(*(run_probe(probe) for probe in probes)))
        status = overall(probes, checks)
        body = Health(status=status, version=env.get("APP_VERSION") or "dev", checks=checks)
        return JSONResponse(body.model_dump(mode="json"), status_code=503 if status == "unavailable" else 200)

    return router
