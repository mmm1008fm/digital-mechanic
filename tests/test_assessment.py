import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.diagnostics.adapter import DemoAdapter, DiagnosticError
from app.diagnostics.assessment import CardSet, load_cards, manual_assessor
from app.knowledge.registry import KnowledgeStore
from app.main import DEMO_MANIFEST, create_app

VEHICLE = "demo-vehicle-01"
ANOMALY = f"/api/vehicles/{VEHICLE}/sessions/demo-session-002"


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    path = tmp_path_factory.mktemp("corpus") / "knowledge.sqlite3"
    store = KnowledgeStore(path)
    store.initialize()
    store.import_manifest(DEMO_MANIFEST)
    return path


@pytest.fixture
def knowledge(corpus, tmp_path):
    return KnowledgeStore(Path(shutil.copy(corpus, tmp_path / "knowledge.sqlite3")))


class PlainAdapter:
    """Адаптер не учебного типа: сервер не импортирует учебный корпус сам."""

    def __init__(self, result=None):
        self.demo = DemoAdapter()
        self.result = result

    def list_vehicles(self):
        return self.demo.list_vehicles()

    def list_sessions(self, vehicle_id):
        return self.demo.list_sessions(vehicle_id)

    def get_result(self, vehicle_id, session_id):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result if self.result is not None else self.demo.get_result(vehicle_id, session_id)


def demo_anomaly(**changes):
    return {**DemoAdapter().get_result(VEHICLE, "demo-session-002").model_dump(), **changes}


def assessment(tmp_path, adapter=None, knowledge=None, url=ANOMALY):
    app = create_app(adapter, tmp_path / "snapshots.sqlite3", knowledge=knowledge)
    with TestClient(app) as client:
        response = client.get(url)
    assert response.status_code == 200
    view = response.json()
    assert view["state"] == "anomaly"
    return view["assessment"]


def test_demo_anomaly_separates_observation_from_cited_causes(tmp_path, knowledge):
    answer = assessment(tmp_path, knowledge=knowledge)
    assert answer["result_id"] == "demo-result-002"
    assert answer["disposition"] == "answer"
    observation, *technical = answer["claims"]
    assert observation == {
        "kind": "observation",
        "text": "Вымышленный сигнал содержит повторяющийся звуковой признак.",
        "citation_ids": [],
    }
    assert {claim["kind"] for claim in technical} >= {"cause", "check", "norm", "risk"}
    citations = {citation["citation_id"]: citation for citation in answer["citations"]}
    for claim in technical:
        assert len(claim["citation_ids"]) == 1
        assert claim["text"] == citations[claim["citation_ids"][0]]["excerpt"]
    sources = {(citation["document_id"], citation["document_revision"]) for citation in citations.values()}
    assert sources == {("demo-manual-a", "demo-1")}
    cause = next(claim for claim in technical if claim["kind"] == "cause")
    assert citations[cause["citation_ids"][0]]["pdf_page"] == 4
    intake = next(claim for claim in technical if "Впускной клапан" in claim["text"])
    assert intake["kind"] == "norm"
    assert all(part in intake["text"] for part in ("0,25–0,30", "мм", "на холодном двигателе, 20 °C"))


def test_clean_start_imports_demo_corpus_once(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.sqlite3")
    assert assessment(tmp_path, knowledge=store)["disposition"] == "answer"
    before = store.fragments("demo-manual-a", "demo-1")
    assert assessment(tmp_path, knowledge=store)["disposition"] == "answer"
    assert store.fragments("demo-manual-a", "demo-1") == before


@pytest.mark.parametrize(
    ("result", "phrase"),
    [
        (demo_anomaly(anomaly_code="F99"), "нет проверенной карточки"),
        (demo_anomaly(anomaly_code=None), "нет проверенной карточки"),
        (demo_anomaly(engine_model="УЧ-ДВС-В"), "нет подтверждённых руководств"),
    ],
)
def test_missing_card_or_source_abstains(tmp_path, knowledge, result, phrase):
    answer = assessment(tmp_path, PlainAdapter(result), knowledge)
    assert answer["disposition"] == "abstain"
    assert answer["claims"] == [] and answer["citations"] == []
    assert phrase in answer["message"]


def test_empty_knowledge_base_keeps_session_available(tmp_path):
    answer = assessment(tmp_path, PlainAdapter(), KnowledgeStore(tmp_path / "empty.sqlite3"))
    assert answer["disposition"] == "abstain"
    assert answer["claims"] == []


def test_unreadable_knowledge_base_abstains():
    store = KnowledgeStore(Path("/nonexistent/knowledge.sqlite3"))
    answer = manual_assessor(store)(DemoAdapter().get_result(VEHICLE, "demo-session-002"))
    assert answer.disposition == "abstain"
    assert answer.claims == []


def test_two_admissible_revisions_require_clarification(tmp_path):
    manifest = json.loads(DEMO_MANIFEST.read_text(encoding="utf-8"))
    for entry in manifest["documents"]:
        entry["file"] = str(DEMO_MANIFEST.parent / entry["file"])
        entry["status"] = "approved"
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    store = KnowledgeStore(tmp_path / "knowledge.sqlite3")
    store.initialize()
    store.import_manifest(path)
    answer = assessment(tmp_path, knowledge=store)
    assert answer["disposition"] == "clarify"
    assert answer["claims"] == [] and answer["citations"] == []
    assert "demo-manual-a (demo-1, demo-2)" in answer["message"]


def test_new_code_is_added_by_card_data(knowledge):
    claim = {"kind": "norm", "query": "зазор впускного клапана", "require": ["Впускной"]}
    card = {"title": "Новый тип", "message": "Новый тип.", "claims": [claim]}
    cards = CardSet.model_validate({"cards": {"F99": card}})
    result = DemoAdapter().get_result(VEHICLE, "demo-session-002").model_copy(update={"anomaly_code": "F99"})
    answer = manual_assessor(knowledge, cards)(result)
    assert answer.disposition == "answer"
    assert [claim.kind for claim in answer.claims] == ["observation", "norm"]
    assert "DEMO_UNCLASSIFIED_SOUND" in load_cards().cards


def test_card_without_matching_fragment_abstains(knowledge):
    claim = {"kind": "check", "query": "шатунные вкладыши"}
    card = {"title": "Нет", "message": "Нет.", "claims": [claim]}
    cards = CardSet.model_validate({"cards": {"DEMO_UNCLASSIFIED_SOUND": card}})
    answer = manual_assessor(knowledge, cards)(DemoAdapter().get_result(VEHICLE, "demo-session-002"))
    assert answer.disposition == "abstain"


def test_unlisted_diagnostic_error_becomes_internal_error(tmp_path, knowledge):
    class Unlisted(DiagnosticError):
        pass

    with TestClient(create_app(PlainAdapter(Unlisted()), tmp_path / "s.sqlite3", knowledge=knowledge)) as client:
        response = client.get(ANOMALY)
    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "internal_error", "message": "Внутренняя ошибка сервера диагностики.", "retryable": False},
    }
