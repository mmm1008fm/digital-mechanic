import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.diagnostics.adapter import DemoAdapter, demo_result
from app.diagnostics.assessment import CardSet
from app.diagnostics.excerpts import MAX_CHARS, excerpt, has_unit
from app.diagnostics.questions import (
    answer_question,
    conditional,
    foreign,
    numbers,
    subject,
    tight,
)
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


def test_table_caption_and_column_header_cover_the_question(client):
    """Слова «болтов головки цилиндров» есть только в названии таблицы, «этапы» — только в заголовке столбца."""
    reply = answer(client, "Какой момент окончательной затяжки болтов головки цилиндров?")
    [claim] = reply["claims"]
    [citation] = reply["citations"]
    assert claim["kind"] == "norm" and claim["text"] == citation["excerpt"]
    assert claim["text"].startswith("Таблица 4. Момент затяжки болтов головки цилиндров.")
    assert "Момент: 190–210; Ед.: Н·м" in claim["text"]
    assert citation["pdf_page"] == 6
    stages = answer(client, "Перечисли этапы затяжки болтов головки цилиндров")
    rows = [claim["text"] for claim in stages["claims"] if claim["kind"] == "norm"]
    assert [("40–60" in row, "90–110" in row, "190–210" in row) for row in rows] == [
        (True, False, False),
        (False, True, False),
        (False, False, True),
    ]
    assert all("Этап: " in row for row in rows)


def test_rows_of_one_table_that_fit_equally_are_all_given(client):
    """Вопрос не называет клапан: выбрать одну из двух строк значило бы ответить наугад."""
    reply = answer(client, "Какой зазор клапана?")
    assert [claim["kind"] for claim in reply["claims"]] == ["norm", "norm"]
    texts = " ".join(claim["text"] for claim in reply["claims"])
    assert "Впускной клапан; Значение: 0,25–0,30" in texts and "Выпускной клапан; Значение: 0,35–0,40" in texts


def test_answer_is_a_short_excerpt_with_number_and_unit(client):
    reply = answer(client, "Какое давление масла на холостом ходу?", number=1)
    [claim] = reply["claims"]
    [citation] = reply["citations"]
    assert claim["text"] == citation["excerpt"]
    assert claim["text"] == (
        "Давление масла на холостом ходу должно быть не ниже 100 кПа (1,0 кгс/см²) при температуре масла 80 °C."
    )
    assert citation["pdf_page"] == 6


@pytest.mark.parametrize(
    ("question", "present", "absent"),
    [
        ("Какой зазор выпускного клапана?", "0,35–0,40", "0,25–0,30"),
        ("Какой момент окончательной затяжки болтов головки?", "190–210", "40–60"),
        # Пункт 2.5 тоже про давление масла, но норматива в нём нет.
        ("Какое давление масла?", "100 кПа", "остановите двигатель"),
    ],
)
def test_fragments_that_do_not_answer_are_cut(client, question, present, absent):
    reply = answer(client, question)
    assert len(reply["claims"]) == len(reply["citations"]) == 1
    assert present in reply["claims"][0]["text"] and absent not in reply["claims"][0]["text"]


@pytest.mark.parametrize(
    ("question", "kinds", "phrase"),
    [
        ("Почему это опасно?", ["risk", "risk"], "ускоряет износ распределительного вала"),
        # О перегоне отвечает только выдержка про остановку двигателя: «ускоряет износ» к вопросу не относится.
        ("Можно ли доехать до базы своим ходом?", ["risk"], "остановите двигатель"),
        ("Что проверить в первую очередь?", ["check", "check", "norm", "norm"], "Проверьте тепловые зазоры клапанов"),
        ("В чём причина?", ["cause"], "Вероятные причины повторяющегося стука"),
    ],
)
def test_question_without_a_unit_is_about_the_session_anomaly(client, question, kinds, phrase):
    reply = answer(client, question)
    assert reply["disposition"] == "answer"
    assert "DEMO_UNCLASSIFIED_SOUND" in reply["message"]
    first, *rest = reply["claims"]
    assert (first["kind"], first["citation_ids"]) == ("observation", [])
    assert "DEMO_UNCLASSIFIED_SOUND" in first["text"]
    assert [claim["kind"] for claim in rest] == kinds
    assert all(claim["citation_ids"] for claim in rest)
    texts = " ".join(claim["text"] for claim in reply["claims"])
    assert phrase in texts
    # Описание от ML недоверенное: в ответ не попадает.
    assert demo_result(2, "anomaly").observations[0] not in texts
    assert sources(reply) == {("demo-manual-a", "demo-1")}


def test_anomaly_question_without_a_card_or_anomaly_is_not_answered(corpus, client):
    store = KnowledgeStore(corpus)
    reply = answer_question(store, demo_result(2, "anomaly"), "Почему это опасно?", cards=CardSet(cards={}))
    assert (reply.disposition, reply.claims, reply.citations) == ("abstain", [], [])
    assert "Данных недостаточно" in reply.message and "дефектовка" in reply.message
    # В карточке учебного отклонения нет способов ремонта.
    repair = answer(client, "Как это устранить?")
    assert repair["disposition"] == "abstain" and "дефектовка" in repair["message"]
    # Сессия без отклонения: предмет взять неоткуда.
    assert answer(client, "Почему это опасно?", number=1)["disposition"] == "clarify"


@pytest.mark.parametrize(
    "question",
    [
        "Какое давление в шинах?",
        "Сколько масла заливать в двигатель?",
        # Слово «термостат» в руководстве есть только рядом с кодом детали.
        "Какая температура открытия термостата?",
        "Можно ли заливать воду вместо антифриза?",
        "Как отрегулировать форсунки?",
    ],
)
def test_question_outside_the_manual_is_refused_with_defect_inspection(client, question):
    reply = answer(client, question)
    assert reply["disposition"] == "abstain"
    assert "мотористу на дефектовку" in reply["message"]


def test_norm_of_another_modification_is_refused():
    assert foreign("УМ-712", "Основные параметры и характеристики УМ-71245-20")
    assert foreign("УМ-712", "Основные параметры УМ- УМ- и характеристики 71201-40 71221")
    assert not foreign("УМ-712", "Основные параметры двигателей УМ-712, УМ-7121")
    assert not foreign("УМ-712", "Основные параметры и характеристики")


def fragment(number, text, kind="paragraph", cells=(), headers=(), caption=None):
    return {
        "evidence_id": f"synthetic:{number}",
        "kind": kind,
        "text": text,
        "section": None,
        "table_caption": caption,
        "headers": json.dumps(list(headers), ensure_ascii=False),
        "cells": json.dumps(list(cells), ensure_ascii=False),
        "continued_from_page": None,
    }


def asked(question):
    return subject(question, "УЧ-ДВС-А")[0]


def test_excerpt_from_a_page_merged_into_one_paragraph_is_short():
    """Разбор PDF слил страницу в один абзац: в ответ идёт предложение с нормативом, а не страница."""
    norm = "Давление масла в прогретом двигателе должно быть в пределах 250–450 кПа (2,5–4,5 кгс/см²)."
    filler = "Перед пуском проверьте уровень топлива в баке и состояние приводных ремней. " * 40
    row = fragment(1, f"{filler}{norm} {filler}")
    found = excerpt(row, [row], asked("Какое давление масла в прогретом двигателе?"))
    assert found.text == norm and found.valued and len(found.text) <= MAX_CHARS
    assert excerpt(row, [row], asked("Какое давление в шинах?")) is None


def test_excerpt_of_a_fault_table_merged_into_a_paragraph_starts_at_the_symptom():
    text = (
        "тель топливного насоса   Двигатель перегревается   Неисправен термостат   Заменить термостат   "
        "Ослаблен ремень привода насоса   Натянуть ремень"
    )
    row = fragment(1, text)
    found = excerpt(row, [row], asked("Двигатель перегревается, какие причины?"), tail="open")
    assert found.text.startswith("… Двигатель перегревается Неисправен термостат")
    assert "топливного насоса" not in found.text


def test_rows_under_a_table_group_title_answer_together():
    """Строки таблицы неисправностей разбиты разбором по строкам PDF: вопрос покрывает заголовок группы."""
    caption, headers = "Таблица 9", ["Причина", "Способ устранения"]
    lines = [
        ("7 СТУК В ДВИГАТЕЛЕ",),
        ("7.1 Изношены вкладыши", "Заменить вкладыши"),
        ("8 ДАВЛЕНИЕ МАСЛА НИЖЕ НОРМЫ",),
        ("8.1 Недостаточно масла в кар-", "Долить масло до метки"),
        ("тере",),
        ("8.2 Засорён маслоприёмник", "Промыть маслоприёмник"),
        ("9 ДВИГАТЕЛЬ ДЫМИТ",),
        ("9.1 Изношены кольца", "Заменить кольца"),
    ]
    page = [
        fragment(number, " ".join(cells), "table_row", cells, headers, caption) for number, cells in enumerate(lines)
    ]
    question = asked("Давление масла ниже нормы, какие причины?")
    texts = {excerpt(row, page, question).text for row in page[2:6]}
    joined = (
        "Таблица 9. 8 ДАВЛЕНИЕ МАСЛА НИЖЕ НОРМЫ. 8.1 Недостаточно масла в кар- Долить масло до метки тере "
        "8.2 Засорён маслоприёмник Промыть маслоприёмник"
    )
    assert texts == {joined}
    assert excerpt(page[1], page, question) is None and excerpt(page[7], page, question) is None


def test_table_record_wrapped_over_several_lines_answers_as_one_row():
    """Ячейка с названием детали перенесена вёрсткой на три строки: слова вопроса разнесены по ним."""
    caption, headers = "Таблица 1 Моменты затяжки", ["Детали крепления", "Момент, Н·м"]
    lines = [
        ("Крепёж учебного узла:",),
        ("Болты крепления", "Предварительный момент затяжки: 40±5"),
        ("крышки учебной", "Окончательный момент: довернуть на 90°"),
        ("опоры",),
        ("Болты крепления", "Момент затяжки: 20–25"),
        ("учебного насоса",),
    ]
    page = [
        fragment(number, " ".join(cells), "table_row", cells, headers, caption) for number, cells in enumerate(lines)
    ]
    question = asked("Какой момент затяжки крышки учебной опоры?")
    texts = {excerpt(row, page, question).text for row in page[1:4]}
    body = "Болты крепления Предварительный момент затяжки: 40±5 крышки учебной Окончательный момент: довернуть на 90° опоры"
    assert len(texts) == 1 and texts.pop().endswith(body)
    assert excerpt(page[4], page, question) is None and excerpt(page[5], page, question) is None
    pump = excerpt(page[5], page, asked("Какой момент затяжки болтов учебного насоса?"))
    assert pump.text.endswith("Болты крепления Момент затяжки: 20–25 учебного насоса") and "крышки" not in pump.text


def test_figure_number_is_not_a_unit_and_degrees_written_with_letter_o_are():
    assert not has_unit("Рисунок 3а – Скоростная характеристика двигателя УЧ-ДВС-А-30")
    assert has_unit("поддерживать температуру жидкости в пределах 70…95оС")


def test_pages_agree_on_values_not_on_small_counts():
    """«±2°», «1 раз» и номер рисунка не делают выдержку про соседнюю строку подтверждением нормы."""
    assert numbers("Предварительный момент 60 ± 4 (S=13), довернуть на 105° ± 2°, болты используются 1 раз (рис. 7)") == {
        "60",
        "13",
        "105",
    }
    assert numbers("Довернуть болты на 80º±2º. Предварительный момент 60 ± 4") == {"80", "60"}


def test_filling_verb_is_not_an_answer_to_a_capacity_question():
    capacity = asked("Какая заправочная ёмкость системы охлаждения?")
    row = fragment(1, "Затем залить в систему охлаждения чистую воду и 3 г/л присадки.")
    assert excerpt(row, [row], capacity) is None
    assert len(capacity) == 3
    # В обратную сторону синоним работает: «сколько заливать» ищет заправочный объём.
    fill = asked("Сколько масла заливать в систему смазки?")
    row = fragment(2, "Заправочный объём масла системы смазки, л 17")
    assert excerpt(row, [row], fill) is not None


def test_two_question_words_from_different_sentences_do_not_cover():
    row = fragment(1, "Присадка в количестве 0,3% (масс). Для двигателей серии УЧ допускается летнее топливо.")
    found = excerpt(row, [row], [*asked("Какая масса двигателя?"), frozenset({"двигател"})])
    assert found is not None and not tight(found)


def test_question_words_only_in_a_condition_are_not_the_value():
    power = asked("Какая номинальная мощность двигателя?")
    assert conditional(power, "Удельный расход топлива при 210 205 номинальной мощности, г/кВт·ч 210")
    assert not conditional(power, "Номинальная мощность, кВт 150 при частоте 2000 мин-1")
