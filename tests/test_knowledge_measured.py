"""Сравнение измеренного значения с нормативом: арифметика, единицы и случаи, когда сравнивать нельзя."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.knowledge.measured import Limits, find_measurement, parse_limits
from app.main import create_app

QUESTIONS = "/api/vehicles/demo-vehicle-01/sessions/demo-session-002/questions"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    with TestClient(create_app(db_path=tmp_path_factory.mktemp("stand") / "s.sqlite3")) as stand:
        yield stand


def ask(client, question):
    response = client.post(QUESTIONS, json={"result_id": "demo-result-002", "question": question})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(
    ("value", "limits"),
    [
        ("0,25–0,30", Limits(0.25, 0.30)),
        ("190-210", Limits(190, 210)),
        ("не ниже 100", Limits(100, None)),
        ("не более 0,15", Limits(None, 0.15)),
        ("около 5", None),
        ("0,30–0,25", None),
    ],
)
def test_limits_are_read_only_from_clear_forms(value, limits):
    assert parse_limits(value) == limits


@pytest.mark.parametrize(
    ("question", "unit", "found"),
    [
        ("Зазор 0,45 мм, это нормально?", "мм", (0.45, True)),
        ("Намерил зазор 0,28, годится?", "мм", (0.28, False)),
        ("Какой зазор при 20 °C?", "мм", None),
        ("Давление 150 кПа на 2000 об/мин", "кПа", (150.0, True)),
        ("Зазор 0,25–0,30 это на холодном?", "мм", None),
        ("Зазор 0,28", "мм", None),
        ("Зазор 0,25 мм или 0,30 мм?", "мм", None),
        ("Прокладка 4090.1003020 подходит, это нормально?", "мм", None),
    ],
)
def test_measurement_is_a_number_in_the_norm_unit_or_with_intent(question, unit, found):
    assert find_measurement(question, unit) == found


@pytest.mark.parametrize(
    ("question", "verdict"),
    [
        ("Зазор впускного клапана 0,45 мм, это нормально?", "выше допуска на 0,15 мм"),
        ("Зазор впускного клапана 0,28 мм, это нормально?", "в допуске"),
        ("Зазор впускного клапана 0,25 мм в норме?", "в допуске"),
        ("Зазор выпускного клапана 0,30 мм в норме?", "ниже допуска на 0,05 мм"),
        ("Давление масла на холостом ходу 80 кПа, это нормально?", "ниже допуска на 20 кПа"),
        ("Затянул головку окончательно на 180 Н·м, нормально?", "ниже допуска на 10 Н·м"),
    ],
)
def test_verdict_with_verbatim_norm_and_its_page(client, question, verdict):
    body = ask(client, question)
    assert body["disposition"] == "answer"
    assert verdict in body["message"] and "Решение принимает механик" in body["message"]
    norm, check = body["claims"]
    assert (norm["kind"], check["kind"]) == ("norm", "check")
    assert norm["text"] == body["citations"][0]["excerpt"]
    assert verdict in check["text"] and check["citation_ids"] == norm["citation_ids"]


def test_number_without_unit_says_which_unit_was_assumed(client):
    check = ask(client, "Намерил зазор на впуске 0,28, годится?")["claims"][1]
    assert "в допуске" in check["text"] and "принята как в руководстве: мм" in check["text"]


@pytest.mark.parametrize(
    ("question", "disposition", "part"),
    [
        ("Зазор клапана 0,3 мм в норме?", "clarify", "впускного и выпускного"),
        ("Момент затяжки головки 200 Н·м, это нормально?", "clarify", "несколько нормативов"),
        ("Зазор впускного клапана на прогретом двигателе 0,30 мм норма?", "abstain", "только для холодного"),
        ("Давление масла 150 кПа на 2000 об/мин это нормально?", "abstain", "только для холостого хода"),
        ("Давление впрыска форсунок 200, это нормально?", "abstain", "не нашлось"),
    ],
)
def test_no_verdict_when_norm_is_ambiguous_out_of_condition_or_missing(client, question, disposition, part):
    body = ask(client, question)
    assert body["disposition"] == disposition and part in body["message"]
    assert "допуска" not in json.dumps(body, ensure_ascii=False)


def test_plain_question_about_the_norm_is_not_a_measurement(client):
    for question in ["Какой зазор впускного клапана?", "Какой зазор впускного клапана при 20 °C?"]:
        body = ask(client, question)
        assert body["disposition"] == "answer" and "Сравнение" not in body["message"]


def test_without_cards_there_is_no_comparison(tmp_path):
    missing = Path(tmp_path / "no-cards.json")
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3", cards_path=missing)) as stand:
        body = ask(stand, "Зазор впускного клапана 0,45 мм, это нормально?")
    assert "Сравнение" not in body["message"]
