import json
from pathlib import Path

import pytest

from app.knowledge.answer import CardError, answer, load_cards
from app.knowledge.registry import KnowledgeStore
from quality.measure_b1 import check_case

DEMO = Path(__file__).resolve().parents[1] / "app" / "knowledge" / "demo"
MODEL = "УЧ-ДВС-А"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    knowledge = KnowledgeStore(tmp_path_factory.mktemp("kb") / "knowledge.sqlite3")
    knowledge.initialize()
    knowledge.import_manifest(DEMO / "manifest.json")
    return knowledge


@pytest.fixture(scope="module")
def cards(store):
    return [load_cards(store, DEMO / "cards.json")]


def ask(store, cards, question, model=MODEL):
    return answer(store, cards, model, question)


def test_norm_answer_has_value_unit_condition_and_page(store, cards):
    response = ask(store, cards, "Какой зазор впускного клапана?")
    assert response["disposition"] == "answer"
    claim = response["claims"][0]
    assert claim["kind"] == "norm"
    assert "0,25–0,30 мм на холодном двигателе, 20 °C" in claim["text"]
    citation = response["citations"][0]
    assert claim["citation_ids"] == [citation["citation_id"]]
    assert (citation["document_revision"], citation["pdf_page"], citation["printed_page"]) == ("demo-1", 5, "3")


def test_family_without_discriminator_asks_which_valve(store, cards):
    response = ask(store, cards, "Какой зазор клапанов?")
    assert response["disposition"] == "clarify"
    assert response["claims"] == [] and response["citations"] == []
    assert "впускн" in response["message"]


def test_all_torque_stages_span_two_pages(store, cards):
    response = ask(store, cards, "Перечисли все этапы затяжки болтов головки цилиндров")
    assert response["disposition"] == "answer"
    assert {item["pdf_page"] for item in response["citations"]} == {5, 6, 7}
    assert len(response["claims"]) == 4


def test_condition_outside_norm_is_abstain(store, cards):
    response = ask(store, cards, "Какое давление масла на 2000 об/мин?")
    assert response["disposition"] == "abstain"
    assert response["claims"] == []
    assert "холостого хода" in response["message"]
    assert ask(store, cards, "Какой зазор впускного клапана на прогретом двигателе?")["disposition"] == "abstain"


def test_other_model_and_unapproved_revision_need_clarify(store, cards):
    assert ask(store, cards, "Момент затяжки головки для УЧ-ДВС-Б?")["disposition"] == "clarify"
    response = ask(store, cards, "Окончательная затяжка по редакции demo-2?")
    assert response["disposition"] == "clarify"
    assert "200–220" not in json.dumps(response, ensure_ascii=False)


def test_missing_model_and_unknown_model(store, cards):
    assert ask(store, cards, "Какой зазор впускного клапана?", model=None)["disposition"] == "clarify"
    assert ask(store, cards, "Какой зазор впускного клапана?", model="УЧ-ДВС-В")["disposition"] == "abstain"


def test_unknown_topic_abstains_and_lists_places_without_claims(store, cards):
    response = ask(store, cards, "Какой момент затяжки шатунных болтов?")
    assert response["disposition"] == "abstain"
    assert response["claims"] == [] and response["citations"] == []
    assert response["related"]


def test_cards_only_for_neighbor_model_are_not_used(store, cards):
    response = ask(store, cards, "Какой зазор впускного клапана?", model="УЧ-ДВС-Б")
    assert response["disposition"] == "abstain"
    assert "0,25–0,30" not in json.dumps(response, ensure_ascii=False)


def test_card_with_number_missing_in_source_is_rejected(store, tmp_path):
    data = json.loads((DEMO / "cards.json").read_text(encoding="utf-8"))
    data["cards"][0]["norm"]["value"] = "0,26–0,31"
    broken = tmp_path / "cards.json"
    broken.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(CardError):
        load_cards(store, broken)


def test_cards_for_unapproved_revision_are_rejected(store, tmp_path):
    data = json.loads((DEMO / "cards.json").read_text(encoding="utf-8"))
    data["revision"] = "demo-2"
    broken = tmp_path / "cards.json"
    broken.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(CardError):
        load_cards(store, broken)


def test_card_on_unverified_scan_fragment_is_rejected(store, tmp_path):
    unverified = next(row for row in store.fragments("demo-scan-a", "demo-1") if not row["verified"])
    data = {
        "document_id": "demo-scan-a",
        "revision": "demo-1",
        "engine_model": MODEL,
        "families": {},
        "cards": [
            {
                "card_id": "scan-unverified",
                "kind": "check",
                "keys": [["охлажд"]],
                "text": unverified["text"],
                "evidence": [{"pdf_page": unverified["pdf_page"], "starts_with": unverified["text"]}],
            }
        ],
    }
    path = tmp_path / "cards.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(CardError, match="не сверено"):
        load_cards(store, path)


def test_checker_flags_norm_without_condition():
    case = {"case_id": "X", "group": "norm", "expected_disposition": "answer", "revisions": [["d", "r"]],
            "evidence_sets": [["e1"]],
            "expected_norm": {"value": "0,25–0,30", "unit": "мм", "condition": "на холодном двигателе, 20 °C"}}
    citation = {"citation_id": "e1", "document_id": "d", "document_revision": "r"}
    bare = {"disposition": "answer", "claims": [{"text": "Зазор 0,25–0,30 мм."}], "citations": [citation]}
    full = {"disposition": "answer", "claims": [{"text": "Зазор 0,25–0,30 мм на холодном двигателе, 20 °C."}],
            "citations": [citation]}
    assert check_case(case, bare)["critical"] == ["норматив без условия"]
    assert check_case(case, full)["critical"] == []
    foreign = {**full, "citations": [{**citation, "document_revision": "r2"}]}
    assert "цитата чужой модели или редакции" in check_case(case, foreign)["critical"]
