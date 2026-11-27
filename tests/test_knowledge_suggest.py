import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.knowledge.registry import KnowledgeStore
from app.knowledge.search import search
from app.knowledge.suggest import suggestions
from app.main import create_app

DEMO = Path(__file__).resolve().parents[1] / "app" / "knowledge" / "demo"
MODEL = "УЧ-ДВС-А"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    knowledge = KnowledgeStore(tmp_path_factory.mktemp("kb") / "knowledge.sqlite3")
    knowledge.initialize()
    knowledge.import_manifest(DEMO / "manifest.json")
    return knowledge


def test_card_examples_come_first_and_every_hint_finds_something(store):
    items = suggestions(store, MODEL, cards_path=DEMO / "cards.json")
    examples = json.loads((DEMO / "cards.json").read_text(encoding="utf-8"))["examples"]
    assert items[: len(examples)] == examples
    assert all(search(store, MODEL, text, limit=1) for text in items)


def test_without_cards_hints_are_table_titles_of_the_exact_model(store):
    assert suggestions(store, MODEL)[:2] == ["Тепловые зазоры клапанов", "Момент затяжки болтов головки цилиндров"]
    neighbour = suggestions(store, "УЧ-ДВС-Б", cards_path=DEMO / "cards.json")
    assert neighbour and not set(neighbour) & set(json.loads((DEMO / "cards.json").read_text(encoding="utf-8"))["examples"])
    assert suggestions(store, "НЕТ-ТАКОЙ") == []


def test_tables_near_cited_pages_go_first(store):
    torque = next(row for row in store.fragments("demo-manual-a", "demo-1") if row["pdf_page"] == 7 and row["kind"] == "paragraph")
    assert suggestions(store, MODEL, [torque["evidence_id"]])[0] == "Момент затяжки болтов головки цилиндров"


def test_unverified_scan_tables_are_not_suggested(store):
    assert all("охлажд" not in text.casefold() and "термостат" not in text.casefold() for text in suggestions(store, MODEL, limit=50))


def test_route_returns_hints_and_does_not_shadow_manual_routes(tmp_path):
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3")) as client:
        body = client.get("/api/manuals/suggestions", params={"engine_model": MODEL}).json()
        assert body["items"][0] == "Какой зазор впускного клапана?"
        assert client.get("/api/manuals/suggestions").status_code == 422
        assert client.get("/api/manuals/demo-manual-a/demo-1/pages/4").status_code == 200
        assert client.get("/api/manuals/demo-manual-a/demo-1/pdf").headers["content-type"] == "application/pdf"
