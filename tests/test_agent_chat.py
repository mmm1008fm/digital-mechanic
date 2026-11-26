import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from app.agent.chat import ChatAgent
from app.agent.settings import llm_from_env
from app.agent.validation import quoted_values
from app.api.chat import chat_agent
from app.diagnostics.models import Answer
from app.knowledge.registry import KnowledgeStore
from app.knowledge.search import search
from app.main import create_app

DEMO = Path(__file__).resolve().parents[1] / "app" / "knowledge" / "demo"
SESSIONS = "/api/vehicles/demo-vehicle-01/sessions"
TORQUE = "Какой момент окончательной затяжки болтов головки?"
FINAL = "demo-manual-a@demo-1:p6:3f388b148e"


@pytest.fixture(scope="module")
def knowledge(tmp_path_factory):
    store = KnowledgeStore(tmp_path_factory.mktemp("kb") / "knowledge.sqlite3")
    store.initialize()
    store.import_manifest(DEMO / "manifest.json")
    return store


def choose_tool(question: str) -> ToolCallPart:
    """Замена LLM без сети: выбор инструмента по смыслу вопроса."""
    text = question.casefold()
    if "заявк" in text:
        return ToolCallPart("prepare_defect_preview", {"comment": None})
    if "момент" in text or "норматив" in text:
        return ToolCallPart("search_manuals", {"query": question})
    return ToolCallPart("diagnostics", {})


def scripted(claims=lambda returned: []):
    """Модель: первым шагом вызывает инструмент, вторым отдаёт черновик из `claims(результат инструмента)`."""

    def respond(messages, info):
        parts = [part for message in messages for part in message.parts]
        returned = [part.content for part in parts if isinstance(part, ToolReturnPart)]
        if not returned:
            question = [part.content for part in parts if isinstance(part, UserPromptPart)][-1]
            assert {tool.name for tool in info.function_tools} == {
                "diagnostics", "search_manuals", "prepare_defect_preview"
            }
            return ModelResponse(parts=[choose_tool(question)])
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {"claims": claims(returned[-1])})])

    return FunctionModel(respond)


def ask(tmp_path, agent, message, number=2, **extra):
    application = create_app(db_path=tmp_path / "snapshots.sqlite3")
    application.dependency_overrides[chat_agent] = lambda: agent
    with TestClient(application) as client:
        body = {"result_id": f"demo-result-{number:03d}", "message": message, **extra}
        return client.post(f"{SESSIONS}/demo-session-{number:03d}/chat", json=body)


def norm(text, *ids):
    return lambda _: [{"kind": "norm", "text": text, "citation_ids": list(ids)}]


def test_result_question_uses_diagnostics_tool(tmp_path, knowledge):
    reply = ask(tmp_path, ChatAgent(scripted(), knowledge), "Что показала диагностика?").json()
    assert [tool["name"] for tool in reply["tools"]] == ["diagnostics"]
    assert reply["mode"] == "agent"
    answer = reply["answer"]
    assert answer["disposition"] == "answer"
    cited = [claim for claim in answer["claims"] if claim["kind"] != "observation"]
    assert len(cited) < len(answer["claims"])
    assert {claim["kind"] for claim in cited} == {"cause", "check", "norm", "risk"}
    assert all(claim["citation_ids"] for claim in cited)
    assert "Вымышленный сигнал содержит повторяющийся звуковой признак." in [
        claim["text"] for claim in answer["claims"]
    ]


def test_norm_question_uses_manual_search_and_cites_page(tmp_path, knowledge):
    def quote(returned):
        assert returned["engine_model"] == "УЧ-ДВС-А"
        assert {fragment["document_id"] for fragment in returned["fragments"]} == {"demo-manual-a"}
        assert {fragment["revision"] for fragment in returned["fragments"]} == {"demo-1"}
        assert FINAL in [fragment["evidence_id"] for fragment in returned["fragments"]]
        return norm("Окончательная затяжка: 190–210 Н·м на холодном двигателе.", FINAL)(returned)

    response = ask(tmp_path, ChatAgent(scripted(quote), knowledge), TORQUE, history=[
        {"role": "user", "content": "Привет"}, {"role": "assistant", "content": "Слушаю."},
    ])
    assert response.status_code == 200
    reply = response.json()
    assert [tool["name"] for tool in reply["tools"]] == ["search_manuals"]
    answer = Answer.model_validate(reply["answer"])
    assert answer.disposition == "answer"
    assert [(claim.kind, claim.citation_ids) for claim in answer.claims] == [("norm", [FINAL])]
    assert [(source.document_id, source.document_revision, source.pdf_page, source.printed_page)
            for source in answer.citations] == [("demo-manual-a", "demo-1", 6, "4")]


@pytest.mark.parametrize(
    ("text", "ids"),
    [
        ("Окончательная затяжка: 190–210 Н·м.", ["demo-manual-a@demo-1:p6:0000000000"]),
        ("Окончательная затяжка: 190–210 Н·м.", []),
        ("Окончательная затяжка: 190–210 кгс·м.", [FINAL]),
        ("Окончательная затяжка: 250–270 Н·м.", [FINAL]),
        ("Окончательная затяжка выполняется на холодном двигателе.", [FINAL]),
    ],
    ids=["выдуманная ссылка", "без ссылки", "изменённая единица", "изменённое число", "норматив без числа"],
)
def test_unconfirmed_claim_is_dropped(tmp_path, knowledge, text, ids):
    reply = ask(tmp_path, ChatAgent(scripted(norm(text, *ids)), knowledge), TORQUE).json()
    assert [tool["name"] for tool in reply["tools"]] == ["search_manuals"]
    assert reply["answer"]["disposition"] == "abstain"
    assert reply["answer"]["claims"] == [] and reply["answer"]["citations"] == []
    assert "дефектовку" in reply["answer"]["message"]


@pytest.mark.parametrize(
    ("model", "statuses", "text"),
    [
        ("УЧ-ДВС-Б", ("approved",), "Окончательная затяжка: 170–180 Н·м."),
        ("УЧ-ДВС-А", ("under_review",), "Окончательная затяжка: 200–220 Н·м."),
    ],
    ids=["соседняя модель", "чужая редакция"],
)
def test_foreign_fragment_is_never_cited(tmp_path, knowledge, model, statuses, text):
    foreign = next(
        hit for hit in search(knowledge, model, "окончательная затяжка болтов головки", limit=50, statuses=statuses)
        if text.split()[2] in hit.excerpt
    )

    def quote(returned):
        assert foreign.evidence_id not in [fragment["evidence_id"] for fragment in returned["fragments"]]
        return norm(text, foreign.evidence_id)(returned)

    reply = ask(tmp_path, ChatAgent(scripted(quote), knowledge), TORQUE).json()
    assert reply["answer"]["disposition"] == "abstain"
    assert reply["answer"]["claims"] == []


@pytest.mark.parametrize(("number", "state_word"), [(3, "Повторите запись"), (4, "Повторите запись"), (5, "запишите")])
def test_bad_recording_gives_no_engine_conclusions(tmp_path, knowledge, number, state_word):
    def conclude(returned):
        assert returned["diagnostic"]["observations"] == []
        return [
            {"kind": "cause", "text": "Вероятен износ вкладышей.", "citation_ids": []},
            {"kind": "repair", "text": "Замените прокладку головки.", "citation_ids": [FINAL]},
        ]

    for agent in (ChatAgent(scripted(conclude), knowledge), ChatAgent(None, knowledge)):
        reply = ask(tmp_path, agent, "Что с двигателем?", number).json()
        assert reply["answer"]["disposition"] == "clarify"
        assert reply["answer"]["claims"] == []
        assert state_word in reply["answer"]["message"]


def test_timeout_and_missing_settings_use_fallback(tmp_path, knowledge):
    async def hang(messages, info):
        await asyncio.sleep(5)

    def card(result, question):
        return Answer(result_id=result.result_id, disposition="abstain", message=f"Запасной ответ: {question}",
                      claims=[], citations=[])

    assert llm_from_env({}) is None
    for agent in (ChatAgent(FunctionModel(hang), knowledge, fallback=card, timeout=0.05),
                  ChatAgent(None, knowledge, fallback=card)):
        response = ask(tmp_path, agent, TORQUE)
        assert response.status_code == 200
        assert response.json() == {
            "answer": {"result_id": "demo-result-002", "disposition": "abstain",
                       "message": f"Запасной ответ: {TORQUE}", "claims": [], "citations": []},
            "tools": [], "mode": "fallback",
        }
    default = ask(tmp_path, ChatAgent(), TORQUE).json()
    assert default["answer"]["disposition"] == "abstain" and default["mode"] == "fallback"


def test_llm_error_uses_fallback(tmp_path, knowledge):
    def broken(messages, info):
        raise ConnectionError("LLM недоступна")

    reply = ask(tmp_path, ChatAgent(FunctionModel(broken), knowledge), TORQUE)
    assert reply.status_code == 200 and reply.json()["mode"] == "fallback"


class Preview(BaseModel):
    result_id: str
    summary: str


class Previews:
    def __init__(self):
        self.calls = []

    def preview(self, result, comment):
        self.calls.append((result.result_id, comment))
        return Preview(result_id=result.result_id, summary="Акустическое отклонение.")


def test_workorder_tool_only_prepares_preview(tmp_path, knowledge):
    previews = Previews()
    reply = ask(tmp_path, ChatAgent(scripted(), knowledge, previews), "Подготовь заявку на дефектовку").json()
    assert previews.calls == [("demo-result-002", None)]
    assert [name for name in dir(previews) if not name.startswith("_")] == ["calls", "preview"]
    tool = reply["tools"][0]
    assert tool["name"] == "prepare_defect_preview"
    assert tool["preview"] == {"result_id": "demo-result-002", "summary": "Акустическое отклонение."}
    assert "не отправлена" in reply["answer"]["message"]
    assert reply["answer"]["disposition"] == "answer" and reply["answer"]["claims"] == []


def test_workorder_tool_reports_unavailable_service_and_bad_recording(tmp_path, knowledge):
    reply = ask(tmp_path, ChatAgent(scripted(), knowledge), "Оформи заявку").json()
    assert reply["tools"][0]["preview"] is None
    assert reply["answer"]["disposition"] == "abstain"
    assert "Заявки недоступны" in reply["answer"]["message"]
    previews = Previews()
    reply = ask(tmp_path, ChatAgent(scripted(), knowledge, previews), "Оформи заявку", 4).json()
    assert previews.calls == [] and reply["answer"]["disposition"] == "clarify"


def test_stale_result_and_invalid_input(tmp_path, knowledge):
    application = create_app(db_path=tmp_path / "snapshots.sqlite3")
    application.dependency_overrides[chat_agent] = lambda: ChatAgent(scripted(), knowledge)
    with TestClient(application) as client:
        url = f"{SESSIONS}/demo-session-002/chat"
        stale = client.post(url, json={"result_id": "demo-result-001", "message": "Что с двигателем?"})
        assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_result"
        empty = client.post(url, json={"result_id": "demo-result-002", "message": "  "})
        assert empty.status_code == 422 and empty.json()["error"]["code"] == "invalid_input"
        assert client.post(f"{SESSIONS}/unknown/chat", json={"result_id": "x", "message": "?"}).status_code == 404


def test_quoted_values_need_number_and_unit_in_one_fragment():
    row = "Момент: 190–210; Ед.: Н·м; Условие: на холодном двигателе"
    oil = "Давление масла не ниже 80 кПа (0,8 кгс/см²) при температуре масла 80 °C."
    assert quoted_values("Момент 190–210 Н·м.", [row]) == 1
    assert quoted_values("Момент 190-210 Н·м.", [row]) == 1
    assert quoted_values("Давление не ниже 80 кПа (0,8 кгс/см²).", [oil]) == 2
    assert quoted_values("Момент 190–210 кПа.", [row, oil]) is None
    assert quoted_values("Момент 19 Н·м.", [row]) is None
    assert quoted_values("Затяжка на холодном двигателе.", [row]) == 0
    assert json.dumps(quoted_values("Момент 210 Н·м.", [row])) == "null"


def test_unit_must_stand_next_to_its_value_in_fragment():
    oil = "Давление масла не ниже 80 кПа (0,8 кгс/см²) при температуре масла 80 °C."
    torque = "Окончательная затяжка: 190–210 Н·м (19–21 кгс·м)."
    assert quoted_values("Давление не ниже 0,8 кПа.", [oil]) is None
    assert quoted_values("Давление не ниже 80 кгс/см².", [oil]) is None
    assert quoted_values("Затяжка 190–210 кгс·м.", [torque]) is None
    assert quoted_values("Затяжка 19–21 кгс·м.", [torque]) == 1
    assert quoted_values("Температура масла 80 °C.", [oil]) == 1
