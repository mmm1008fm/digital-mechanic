"""Карточки B1 в маршруте вопросов стенда: сначала карточка, иначе прежний ответчик."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import DEMO_CARDS, create_app

QUESTIONS = "/api/vehicles/demo-vehicle-01/sessions/demo-session-002/questions"


def ask(client, question):
    response = client.post(QUESTIONS, json={"result_id": "demo-result-002", "question": question})
    assert response.status_code == 200, response.text
    return response.json()


def test_ambiguous_question_shows_every_fitting_row(tmp_path):
    # Ответчик по руководству сам решает неоднозначный вопрос: показывает обе строки таблицы, карточки не вмешиваются.
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3")) as client:
        body = ask(client, "Какой зазор клапанов?")
    assert body["disposition"] == "answer"
    text = json.dumps(body, ensure_ascii=False)
    assert "Впускной клапан" in text and "Выпускной клапан" in text


def test_card_answers_when_manual_wording_differs(tmp_path):
    question = "С каким усилием в Н·м тянуть ГБЦ на последнем проходе?"
    with TestClient(create_app(db_path=tmp_path / "a.sqlite3", cards_path=tmp_path / "no-cards.json")) as client:
        assert ask(client, question)["disposition"] == "abstain"
    with TestClient(create_app(db_path=tmp_path / "b.sqlite3")) as client:
        body = ask(client, question)
    assert body["disposition"] == "answer" and "190–210" in json.dumps(body, ensure_ascii=False)


def test_norm_from_card_is_shown_verbatim_with_its_page(tmp_path):
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3")) as client:
        body = ask(client, "Какой зазор впускного клапана?")
    assert body["disposition"] == "answer" and body["result_id"] == "demo-result-002"
    claim, citation = body["claims"][0], body["citations"][0]
    assert claim["text"] == citation["excerpt"]
    assert "0,25–0,30" in claim["text"] and citation["pdf_page"] == 5


def test_condition_outside_norm_is_refused_by_card(tmp_path):
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3")) as client:
        body = ask(client, "Какой зазор впускного клапана на прогретом двигателе?")
    assert body["disposition"] == "abstain"
    assert "0,25" not in json.dumps(body, ensure_ascii=False)


def test_question_without_card_goes_to_previous_answerer(tmp_path):
    question = "Какое давление впрыска форсунок?"
    with TestClient(create_app(db_path=tmp_path / "a.sqlite3")) as client:
        with_cards = ask(client, question)
    missing = tmp_path / "no-cards.json"
    with TestClient(create_app(db_path=tmp_path / "b.sqlite3", cards_path=missing)) as client:
        without_cards = ask(client, question)
    assert with_cards == without_cards


def test_broken_cards_do_not_break_answers(tmp_path):
    data = json.loads(Path(DEMO_CARDS).read_text(encoding="utf-8"))
    data["cards"][0]["norm"]["value"] = "0,26–0,31"
    broken = tmp_path / "cards.json"
    broken.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3", cards_path=broken)) as client:
        body = ask(client, "Какой зазор клапанов?")
    # Негодный набор карточек отключается целиком: отвечает прежний ответчик, число из карточки не выдаётся.
    assert "0,26–0,31" not in json.dumps(body, ensure_ascii=False)


def test_chat_without_llm_answers_the_same_way_as_questions(tmp_path):
    chat = QUESTIONS.replace("/questions", "/chat")
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3")) as client:
        for question in ["Какой зазор клапанов?", "Какой зазор впускного клапана?", "Какое давление впрыска форсунок?"]:
            reply = client.post(chat, json={"result_id": "demo-result-002", "message": question, "history": []})
            assert reply.status_code == 200, reply.text
            assert reply.json()["mode"] == "fallback"
            assert reply.json()["answer"] == ask(client, question)
