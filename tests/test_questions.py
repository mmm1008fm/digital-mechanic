import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.diagnostics.adapter import DemoAdapter
from app.knowledge.registry import KnowledgeStore
from app.main import DEMO_MANIFEST, create_app

SESSIONS = "/api/vehicles/demo-vehicle-01/sessions"


def questions(number):
    return f"{SESSIONS}/demo-session-{number:03d}/questions"


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    path = tmp_path_factory.mktemp("corpus") / "knowledge.sqlite3"
    store = KnowledgeStore(path)
    store.initialize()
    store.import_manifest(DEMO_MANIFEST)
    return path


def start(tmp_path, knowledge, adapter=None):
    return TestClient(create_app(adapter, tmp_path / "snapshots.sqlite3", knowledge=knowledge))


@pytest.fixture
def client(corpus, tmp_path):
    knowledge = KnowledgeStore(Path(shutil.copy(corpus, tmp_path / "knowledge.sqlite3")))
    with start(tmp_path, knowledge) as session:
        yield session


def ask(client, question, number=2, result_id=None):
    body = {"result_id": result_id or f"demo-result-{number:03d}", "question": question}
    return client.post(questions(number), json=body)


def answer(client, question, number=2):
    response = ask(client, question, number)
    assert response.status_code == 200
    reply = response.json()
    assert reply["result_id"] == f"demo-result-{number:03d}"
    assert reply["message"]
    if reply["disposition"] != "answer":
        assert reply["claims"] == [] and reply["citations"] == []
    return reply


def sources(reply):
    return {(citation["document_id"], citation["document_revision"]) for citation in reply["citations"]}


def test_norm_answer_carries_value_unit_and_condition_verbatim(client):
    reply = answer(client, "Какой зазор впускного клапана?")
    assert reply["disposition"] == "answer"
    [claim] = reply["claims"]
    [citation] = reply["citations"]
    assert claim["kind"] == "norm"
    assert claim["citation_ids"] == [citation["citation_id"]]
    assert claim["text"] == citation["excerpt"]
    for part in ("Впускной клапан", "0,25–0,30", "мм", "на холодном двигателе, 20 °C"):
        assert part in claim["text"]
    assert sources(reply) == {("demo-manual-a", "demo-1")}
    assert (citation["pdf_page"], citation["printed_page"]) == (5, "3")


def test_normal_state_allows_manual_questions(client):
    reply = answer(client, "Давление масла на холостых в кгс/см2 норма?", number=1)
    assert reply["disposition"] == "answer"
    assert reply["claims"][0]["kind"] == "norm"
    assert "100 кПа (1,0 кгс/см²)" in reply["claims"][0]["text"]


def test_similar_modification_is_never_cited(client):
    reply = answer(client, "Перечисли этапы затяжки болтов головки цилиндров")
    assert reply["disposition"] == "answer"
    assert sources(reply) == {("demo-manual-a", "demo-1")}
    texts = " ".join(claim["text"] for claim in reply["claims"])
    assert "190–210" in texts and "170–180" not in texts
    assert answer(client, "прокладка 4091.1003020")["disposition"] == "abstain"


@pytest.mark.parametrize(
    ("question", "disposition", "phrase"),
    [
        ("Какой момент затяжки шатунных болтов?", "abstain", "мотористу на дефектовку"),
        ("Как настроить мультимедиа?", "abstain", "доступные материалы"),
        ("Какой зазор впускного клапана у УЧ-ДВС-В?", "abstain", "УЧ-ДВС-В"),
        ("Какой момент затяжки болтов головки для УЧ-ДВС-Б?", "clarify", "УЧ-ДВС-Б"),
        ("Какой момент окончательной затяжки по редакции demo-2?", "clarify", "demo-manual-a@demo-2"),
        ("Подскажи норму", "clarify", "Уточните, о какой детали"),
        ("Какое значение для УЧ-ДВС-А?", "clarify", "Уточните, о какой детали"),
    ],
)
def test_unsupported_or_ambiguous_questions(client, question, disposition, phrase):
    reply = answer(client, question)
    assert reply["disposition"] == disposition
    assert phrase in reply["message"]


def test_two_admissible_revisions_require_clarification(tmp_path):
    manifest = json.loads(DEMO_MANIFEST.read_text(encoding="utf-8"))
    for entry in manifest["documents"]:
        entry["file"] = str(DEMO_MANIFEST.parent / entry["file"])
        entry["status"] = "approved"
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    knowledge = KnowledgeStore(tmp_path / "knowledge.sqlite3")
    knowledge.initialize()
    knowledge.import_manifest(path)
    with start(tmp_path, knowledge) as client:
        reply = answer(client, "Какой зазор впускного клапана?")
    assert reply["disposition"] == "clarify"
    assert "demo-manual-a (demo-1, demo-2)" in reply["message"]


def test_empty_knowledge_base_abstains(tmp_path):
    class PlainAdapter:
        demo = DemoAdapter()
        list_vehicles = demo.list_vehicles
        list_sessions = demo.list_sessions
        get_result = demo.get_result

    with start(tmp_path, KnowledgeStore(tmp_path / "empty.sqlite3"), PlainAdapter()) as client:
        assert answer(client, "Какой зазор впускного клапана?")["disposition"] == "abstain"


@pytest.mark.parametrize("result_id", ["demo-result-001", "unknown-result"])
def test_stale_or_foreign_result_is_rejected(client, result_id):
    response = ask(client, "Какой зазор впускного клапана?", result_id=result_id)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "stale_result"


@pytest.mark.parametrize("number", [3, 4, 5])
def test_unusable_recording_does_not_accept_questions(client, number):
    response = ask(client, "Какой зазор впускного клапана?", number)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "request_not_allowed"
    assert response.json()["error"]["message"]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"result_id": "demo-result-002"},
        {"result_id": "demo-result-002", "question": "   "},
        {"result_id": "demo-result-002", "question": "x" * 1001},
        {"result_id": "demo-result-002", "question": "зазор", "extra": 1},
        {"result_id": 2, "question": "зазор"},
    ],
)
def test_invalid_body(client, body):
    response = client.post(questions(2), json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"


def test_unknown_session_is_not_found(client):
    response = client.post(f"{SESSIONS}/unknown/questions", json={"result_id": "x", "question": "зазор"})
    assert response.status_code == 404


def test_question_about_replaced_snapshot_is_stale(corpus, tmp_path):
    class ChangingAdapter(DemoAdapter):
        replaced = False

        def get_result(self, vehicle_id, session_id):
            result = super().get_result(vehicle_id, session_id)
            return result.model_copy(update={"result_id": "demo-result-new"}) if self.replaced else result

    adapter = ChangingAdapter()
    knowledge = KnowledgeStore(Path(shutil.copy(corpus, tmp_path / "knowledge.sqlite3")))
    with start(tmp_path, knowledge, adapter) as client:
        assert ask(client, "Какой зазор впускного клапана?").status_code == 200
        adapter.replaced = True
        response = ask(client, "Какой зазор впускного клапана?")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "stale_result"
        fresh = ask(client, "Какой зазор впускного клапана?", result_id="demo-result-new")
        assert fresh.json()["result_id"] == "demo-result-new"
