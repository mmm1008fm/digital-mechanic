"""Синтетические руководства: реальный поиск, проверка редакции и арифметика по цитате."""

from pathlib import Path

import pytest

from app.api.questions import manual_answerer
from app.diagnostics.adapter import DemoAdapter
from app.diagnostics.models import Answer
from app.knowledge import registry
from app.knowledge.extract import Extraction, Fragment
from app.knowledge.measured import measured_verdict
from app.knowledge.registry import DocumentMeta, KnowledgeStore

MODEL = "УЧ-ДВС-Т"
DEMO = Path(__file__).resolve().parents[1] / "app" / "knowledge" / "demo"
GAP = "Зазор впускного клапана"
QUESTION = f"{GAP} 0,45 мм, это нормально?"


@pytest.fixture
def manual(tmp_path, monkeypatch):
    store = KnowledgeStore(tmp_path / "knowledge.sqlite3")
    store.initialize()

    def register(text, *, model=MODEL, revision="r1", status="approved", source="text"):
        fragments = text if isinstance(text, list) else [Fragment("paragraph", 2, None, 0, text, source=source)]
        extracted = Extraction(fragments, max(f.pdf_page for f in fragments))
        path = tmp_path / "synthetic.pdf"
        path.write_bytes(f"synthetic: {model} {revision} {text}".encode())
        with monkeypatch.context() as patch:
            patch.setattr(registry, "extract_document", lambda *_: extracted)
            store.import_document(DocumentMeta("test-manual", revision, "Учебное руководство", (model,), status), path)
        return store

    return register


@pytest.mark.parametrize(("norm", "question", "verdict"), [
    ("0,25–0,30 мм", QUESTION, "выше допуска на 0,15 мм"),
    ("от 0,25 до 0,30 мм", QUESTION, "выше допуска на 0,15 мм"),
    ("0,25...0,30 мм", QUESTION, "выше допуска на 0,15 мм"),
    ("0,30 ± 0,05 мм", QUESTION, "выше допуска на 0,1 мм"),
    ("0,30+0,06/-0,05 мм", f"{GAP} 0,36 мм в норме?", "в допуске"),
    ("не более 0,15 миллиметра", QUESTION, "выше допуска на 0,3 мм"),
    ("0,00020…0,00025 мм", f"{GAP} 0,00026 мм", "выше допуска на 0,00001 мм"),
])
def test_verbatim_range_and_exact_difference(manual, norm, question, verdict):
    source = f"{GAP} должен быть {norm}."
    result = measured_verdict(manual(source), None, MODEL, question)
    answer = Answer(result_id="test", **result)
    assert answer.disposition == "answer"
    citation, = answer.citations
    assert (citation.excerpt, citation.document_id, citation.document_revision, citation.pdf_page) == (
        source, "test-manual", "r1", 2
    )
    quoted, check = answer.claims
    assert quoted.kind == "norm" and quoted.text == citation.excerpt
    assert check.kind == "check" and f"норматив {norm}: {verdict}." in check.text
    assert quoted.citation_ids == check.citation_ids == [citation.citation_id]
    assert answer.message == (
        f"Сравнение измеренного значения с нормативом руководства: {verdict}. "
        "Сверьте условия измерения со страницей источника. Решение принимает механик."
    )


@pytest.mark.parametrize(("parameter", "norm", "reading", "verdict"), [
    ("Давление масла", "не менее 100 кПа", "80 кПа на 2000 об/мин", "ниже допуска на 20 кПа"),
    ("Давление масла", "не менее 100 кПа", "80 кПа, 2000 об/мин", "ниже допуска на 20 кПа"),
    ("Давление масла", "не ниже 0,8 кгс/см²", "0,7 кгс/см2 при 80 °С", "ниже допуска на 0,1 кгс/см²"),
    ("Давление масла", "0,4–0,6 МПа", "0,5 МПа", "в допуске"),
    ("Давление воздуха", "4–6 бар", "4 бар", "в допуске"),
    ("Температура масла", "80–95 °С", "79 °C", "ниже допуска на 1 °C"),
    ("Температура масла", "не выше 105 ºС", "106 градусов", "выше допуска на 1 °C"),
    ("Момент затяжки", "190 - 210 Н·м", "189 ньютон-метров", "ниже допуска на 1 Н·м"),
    ("Момент затяжки", "2…3 кгс·м", "3 кгс*м", "в допуске"),
    ("Частота вращения", "700…800 об/мин", "800 об/мин", "в допуске"),
    ("Объем масла", "4–5 л", "5 л", "в допуске"),
    ("Напряжение питания", "12–14 В", "10 В", "ниже допуска на 2 В"),
    ("Сила тока", "1–2 А", "2 А", "в допуске"),
    ("Сопротивление датчика", "10–20 Ом", "20 Ом", "в допуске"),
    ("Зазор", "не более 0,15 мм", "0,18 мм", "выше допуска на 0,03 мм"),
])
def test_unit_and_conditions(manual, parameter, norm, reading, verdict):
    store = manual(f"{parameter} должно составлять {norm}.")
    result = measured_verdict(store, None, MODEL, f"{parameter} {reading}, это нормально?")
    assert result is not None and verdict in result["claims"][-1]["text"]


def test_competing_limits_quote_the_source_in_clarification(manual):
    source = "Зазор клапанов на впуске 0,20–0,25 мм, на выпуске 0,35–0,40 мм."
    store = manual(source)
    answer = Answer(result_id="test", **measured_verdict(store, None, MODEL, "Зазор клапанов 0,3 мм в норме?"))
    assert answer.disposition == "clarify" and source in answer.message
    assert "test-manual" in answer.message and "PDF с. 2" in answer.message
    assert "Уточните" in answer.message


def test_second_sentence_and_other_matching_pages_do_not_disappear(manual):
    sources = [
        "Зазор клапана на впуске 0,20–0,25 мм. На выпуске 0,35–0,40 мм.",
        "Зазор клапана при повторной проверке 0,15–0,40 мм.",
    ]
    store = manual([Fragment("paragraph", n, None, 0, text) for n, text in enumerate(sources, 1)])
    answer = measured_verdict(store, None, MODEL, "Зазор клапана 0,3 мм в норме?")
    assert answer["disposition"] == "clarify"
    assert all(text in answer["message"] for text in sources)


def test_separate_table_cells_and_equivalent_limits(manual):
    rows = []
    for n, norm in enumerate(["0,25–0,35", "0,30±0,05"]):
        cells = [GAP, norm, "мм"]
        rows.append(Fragment("table_row", 1, None, n, " ".join(cells), table_caption="Синтетическая таблица",
                             headers=["Параметр", "Допуск", "Ед."], cells=cells))
    answer = measured_verdict(manual(rows), None, MODEL, QUESTION)
    assert answer["disposition"] == "answer" and "выше допуска на 0,1 мм" in answer["message"]


def test_unit_immediately_before_the_limits(manual):
    store = manual(f"{GAP}, мм: 0,30+0,05/-0,02.")
    answer = measured_verdict(store, None, MODEL, f"{GAP} 0,27 мм?")
    assert "ниже допуска на 0,01 мм" in answer["message"]


@pytest.mark.parametrize("question", [
    f"{GAP} 0,25–0,30 мм?", f"{GAP} 0,25...0,30 мм?", f"{GAP} от 0,25 мм до 0,30 мм?",
    f"Какой {GAP} при 20 °C?", f"{GAP} 0,45 в норме?", f"{GAP} 0,45 кПа?",
    f"{GAP} 0,4 мм или 0,5 мм?", f"{GAP} 0,4 мм/с?", f"УЧ-ДВС-Б {QUESTION}",
])
def test_no_arithmetic(manual, question):
    assert measured_verdict(manual(f"{GAP} 0,25–0,30 мм."), None, MODEL, question) is None


@pytest.mark.parametrize("norm", ["около 0,30 мм", "0,30 мм", "0,25…0,30 мм/с", "0,25…0,30 мм²"])
def test_no_inferred_limit(manual, norm):
    assert measured_verdict(manual(f"{GAP} {norm}."), None, MODEL, QUESTION) is None


def test_conflicting_revisions_and_unapproved_evidence(manual):
    source = f"{GAP} 0,25–0,30 мм."
    store = manual(source)
    manual(source, revision="r2", status="under_review")
    assert measured_verdict(store, None, MODEL, "По редакции r2 " + QUESTION) is None
    manual(source, revision="r2")
    assert measured_verdict(store, None, MODEL, QUESTION) is None


@pytest.mark.parametrize(("status", "source"), [("under_review", "text"), ("withdrawn", "text"), ("approved", "ocr")])
def test_only_verified_fragments_of_approved_manuals(manual, status, source):
    store = manual(f"{GAP} 0,25–0,30 мм.", status=status, source=source)
    assert measured_verdict(store, None, MODEL, QUESTION) is None


def test_fallback_with_other_models_cards_and_typo_correction(manual):
    store = manual(f"{GAP} 0,25–0,30 мм.")
    store.import_manifest(DEMO / "manifest.json")
    result = DemoAdapter().get_result("demo-vehicle-01", "demo-session-002").model_copy(update={"engine_model": MODEL})
    respond = manual_answerer(DEMO / "cards.json")
    answer = respond(store, result, "зазр впускнго клапна 0,45 мм, это нормально?")
    assert "Вопрос понят как" in answer.message and "выше допуска на 0,15 мм" in answer.message
    assert {c.document_id for c in answer.citations} == {"test-manual"}
    assert respond(store, result, "УЧ-ДВС-А " + QUESTION).disposition == "clarify"
    ordinary = respond(store, result, f"{GAP} 12 бар, это нормально?")
    assert ordinary.disposition == "answer" and ordinary.citations
    assert "Сравнение" not in ordinary.message


def test_matching_cards_file_does_not_cover_this_parameter(manual):
    store = manual("Длина пружины должна быть 80…90 мм.", model="УЧ-ДВС-А")
    store.import_manifest(DEMO / "manifest.json")
    answer = measured_verdict(store, DEMO / "cards.json", "УЧ-ДВС-А", "Длина пружины 75 мм в норме?")
    assert answer["disposition"] == "answer" and "ниже допуска на 5 мм" in answer["message"]
    assert answer["citations"][0]["document_id"] == "test-manual"
