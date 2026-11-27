"""Замены LLM без сети для тестов агента."""

import json
from pathlib import Path

import httpx2
from fastapi.testclient import TestClient
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from app.diagnostics.adapter import DemoAdapter
from app.diagnostics.neurodvs import NeuroDvsAdapter
from app.knowledge.registry import KnowledgeStore
from app.main import DEMO_MANIFEST, create_app

SESSIONS = "/api/vehicles/demo-vehicle-01/sessions"
TOOL_NAMES = {"diagnostics", "search_manuals", "prepare_defect_preview"}
# Синтетическая машина для адаптера НейроДВС с двигателем учебного корпуса.
VEHICLE = "TEST001"


def demo_knowledge(folder: Path) -> KnowledgeStore:
    store = KnowledgeStore(folder / "knowledge.sqlite3")
    store.initialize()
    store.import_manifest(DEMO_MANIFEST)
    return store


def returned_data(messages) -> list[dict]:
    """Результаты инструментов, которые видит модель. Каждый приходит в конверте недоверенных данных."""
    returned = [part.content for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
    assert all(item["trust"] == "untrusted_data" and item["source"] in TOOL_NAMES for item in returned)
    return [item["data"] for item in returned]


def model(*calls, claims=lambda returned: [], seen: list | None = None) -> FunctionModel:
    """Модель: по очереди вызывает инструменты `calls`, затем отдаёт черновик `claims(результаты)`.
    Вызов — пара из имени и аргументов либо функция от вопроса механика. В `seen` копятся результаты."""

    def respond(messages, info):
        assert {tool.name for tool in info.function_tools} >= TOOL_NAMES
        returned = returned_data(messages)
        if len(returned) < len(calls):
            call = calls[len(returned)]
            if callable(call):
                parts = [part for message in messages for part in message.parts]
                call = call([part.content for part in parts if isinstance(part, UserPromptPart)][-1])
            return ModelResponse(parts=[ToolCallPart(*call)])
        if seen is not None:
            seen[:] = returned
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {"claims": claims(returned)})])

    return FunctionModel(respond)


def choose_tool(question: str) -> tuple[str, dict]:
    """Выбор инструмента по смыслу вопроса, как его сделала бы LLM."""
    text = question.casefold()
    if "заявк" in text:
        return "prepare_defect_preview", {"comment": None}
    if "момент" in text or "норматив" in text:
        return "search_manuals", {"query": question}
    return "diagnostics", {}


def chat(client: TestClient, message: str, number: int = 2, **extra):
    body = {"result_id": f"demo-result-{number:03d}", "message": message, **extra}
    return client.post(f"{SESSIONS}/demo-session-{number:03d}/chat", json=body)


def demo_client(tmp_path: Path, knowledge: KnowledgeStore, llm: FunctionModel | None = None, **options) -> TestClient:
    return TestClient(create_app(db_path=tmp_path / "app.sqlite3", knowledge=knowledge, llm=llm, **options))


class ChangingAdapter(DemoAdapter):
    """Результат сессии меняется после первого чтения, то есть пока работает агент."""

    def __init__(self) -> None:
        super().__init__()
        self.reads = 0

    def get_result(self, vehicle_id, session_id):
        self.reads += 1
        result = super().get_result(vehicle_id, session_id)
        return result if self.reads == 1 else result.model_copy(update={"result_id": "demo-result-002-new"})


def neurodvs_adapter(tmp_path: Path, responses: dict[str, dict]) -> NeuroDvsAdapter:
    """Адаптер НейроДВС поверх вымышленного сервиса: ответ `POST /diagnose` берётся из `responses` по сессии."""
    catalog = {
        "vehicles": [
            {
                "vehicle_id": VEHICLE,
                "garage_no": "Т-1",
                "make": "Марка",
                "model": "Марка-100",
                "engine_model": "УЧ-ДВС-А",
                "sessions": [{"session_id": key, "checked_at": "2026-10-01T09:30:00+03:00"} for key in responses],
            }
        ]
    }
    path = tmp_path / "vehicles.json"
    path.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")

    def service(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json=responses[json.loads(request.content)["session_id"]])

    return NeuroDvsAdapter("http://ml.test", path, transport=httpx2.MockTransport(service))


def diagnosis(session_id: str, status: str, description: str) -> dict:
    anomaly = status == "anomaly"
    failed = status == "check_failed"
    return {
        "vehicle_id": VEHICLE,
        "session_id": session_id,
        "status": status,
        "anomaly_type": "F02" if anomaly else None,
        "anomaly_title": "Учебное отклонение" if anomaly else None,
        "anomaly_score": None if failed else (0.81 if anomaly else 0.05),
        "confidence": None if failed else 0.74,
        "signal_quality": "bad" if failed else "good",
        "description": description,
        "model_version": "mock-v1",
    }
