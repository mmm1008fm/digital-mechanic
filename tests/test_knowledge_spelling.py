"""Опечатки и раскладка: исправляется только то, чего нет в руководствах модели, и это видно механику."""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.knowledge.registry import KnowledgeStore
from app.knowledge.spelling import Vocabulary, correct_question, one_edit, vocabulary
from app.knowledge.text import terms
from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "app" / "knowledge" / "demo"
MODEL = "УЧ-ДВС-А"
QUESTIONS = "/api/vehicles/demo-vehicle-01/sessions/demo-session-002/questions"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    knowledge = KnowledgeStore(tmp_path_factory.mktemp("kb") / "knowledge.sqlite3")
    knowledge.initialize()
    knowledge.import_manifest(DEMO / "manifest.json")
    return knowledge


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("зазр", "зазор", True),
        ("зазоор", "зазор", True),
        ("зозор", "зазор", True),
        ("зазро", "зазор", True),
        ("зазор", "зазор", False),
        ("зазор", "затяжка", False),
        ("зр", "зазор", False),
    ],
)
def test_one_edit(left, right, expected):
    assert one_edit(left, right) is expected


@pytest.mark.parametrize(
    ("question", "fixed"),
    [
        ("Какой зазр впускного клапна?", "Какой зазор впускного клапан?"),
        ("Момент затжки болтов голвки", "Момент затяжки болтов головки"),
        ("Давление масла на холстом ходу", "Давление масла на холостом ходу"),
        ("pfpjh dgecryjuj rkfgfyf", "зазор впускного клапана"),
    ],
)
def test_typos_and_wrong_layout_are_fixed(store, question, fixed):
    assert correct_question(store, MODEL, question)[0] == fixed


@pytest.mark.parametrize(
    "question",
    [
        "Что может давать сигнал DEMO_UNCLASSIFIED_SOUND?",
        "Какой номер прокладки 4090.1003020 входит в комплект?",
        "Зазор впускного клапана 0,45 мм, это нормально?",
        "Какое давление впрыска форсунок?",
        "Порядок замены прокладки ГБЦ",
        "Можно ли ехать на базу?",
        "Можно ли доехать до базы?",
        "Создай заявку, замечание: стук слышен на холодную",
    ],
)
def test_codes_numbers_and_ordinary_words_are_left_alone(store, question):
    assert correct_question(store, MODEL, question) == (question, [])


@pytest.mark.parametrize(
    ("question", "manual_word"),
    [
        ("Можно ли ехать на базу?", "фазу"),
        ("Можно ли доехать до базы?", "фазы"),
    ],
)
def test_drive_destination_is_preserved_even_if_a_close_word_exists(store, monkeypatch, question, manual_word):
    vocab = Vocabulary()
    vocab.words[manual_word] = 10
    monkeypatch.setattr("app.knowledge.spelling.vocabulary", lambda *_: vocab)

    assert correct_question(store, MODEL, question) == (question, [])


def test_parallel_stemming_and_correction_match_serial_results(store):
    cases = [
        (MODEL, "Какой зазр впускного клапна?"),
        ("УЧ-ДВС-Б", "Порядок замены прокладки головки цилиндров"),
        ("НЕТ-ТАКОЙ", "Давление масла на холстом ходу"),
    ] * 24

    def normalize(case):
        model, question = case
        return terms(question), correct_question(store, model, question)

    expected = [normalize(case) for case in cases[:3]] * 24
    previous_interval = sys.getswitchinterval()
    try:
        sys.setswitchinterval(0.0001)
        with ThreadPoolExecutor(max_workers=8) as executor:
            assert list(executor.map(normalize, cases)) == expected
    finally:
        sys.setswitchinterval(previous_interval)


def test_no_question_of_the_gold_set_is_changed(store):
    for name in ("demo-tune.json", "demo-holdout.json"):
        for case in json.loads((ROOT / "quality" / "gold" / name).read_text(encoding="utf-8"))["cases"]:
            if case["engine_model"]:
                assert correct_question(store, case["engine_model"], case["question"])[1] == [], case["case_id"]


def test_vocabulary_is_of_the_exact_model_only(store):
    own, neighbour = vocabulary(store, MODEL), vocabulary(store, "УЧ-ДВС-Б")
    only_own = [word for word in own.words if word not in neighbour.words and len(word) >= 6]
    assert only_own, "в учебных руководствах двух моделей должны быть разные слова"
    # Слово, которое есть только в руководстве другой модели, для этой модели подсказкой не служит.
    word = max(only_own, key=len)
    spoiled = word[: len(word) // 2] + word[len(word) // 2 + 1 :]
    assert correct_question(store, MODEL, spoiled)[0] == word
    assert correct_question(store, "УЧ-ДВС-Б", spoiled)[0] != word
    assert correct_question(store, "НЕТ-ТАКОЙ", "зазр клапана") == ("зазр клапана", [])


def test_answer_says_how_the_question_was_understood(tmp_path):
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3")) as client:
        typo = client.post(QUESTIONS, json={"result_id": "demo-result-002", "question": "Какой зазр впускного клапна?"}).json()
        clean = client.post(QUESTIONS, json={"result_id": "demo-result-002", "question": "Какой зазор впускного клапана?"}).json()
        layout = client.post(QUESTIONS, json={"result_id": "demo-result-002", "question": "pfpjh dgecryjuj rkfgfyf"}).json()
    assert typo["disposition"] == "answer" and typo["message"].startswith("Вопрос понят как: «Какой зазор впускного")
    assert typo["claims"] == clean["claims"] and "Вопрос понят как" not in clean["message"]
    assert layout["disposition"] == "answer" and "«зазор впускного клапана»" in layout["message"]


def test_report_matches_live_measure():
    table = json.loads((ROOT / "quality" / "reports" / "typos-demo.json").read_text(encoding="utf-8"))["table"]
    assert table["без порчи"]["без исправления"] == table["без порчи"]["с исправлением"]
    for variant in ("пропущена буква", "переставлены буквы", "латинская раскладка"):
        assert table[variant]["с исправлением"]["ok"]["n"] > table[variant]["без исправления"]["ok"]["n"]
        assert table[variant]["с исправлением"]["critical"]["n"] == 0
