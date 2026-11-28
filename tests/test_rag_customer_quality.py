"""Контроль ответов по синтетическим фрагментам двух руководств учебной модели."""

import pytest

from app.diagnostics.adapter import demo_result
from app.diagnostics.assessment import CardSet
from app.diagnostics.questions import answer_question
from app.knowledge.extract import Fragment
from app.knowledge.registry import DocumentMeta, KnowledgeStore


MODEL = "УЧ-ДВС-А"
TRIP = "Можно ли своим ходом перегнать машину на базу?"


def manual(tmp_path, *documents):
    store = KnowledgeStore(tmp_path / "synthetic.sqlite3")
    store.initialize()
    with store.connect() as db:
        for doc, fragments in documents:
            meta = DocumentMeta(doc, "1", doc, (MODEL,), "approved")
            db.execute("INSERT INTO documents VALUES (?, '1', ?, 'approved', ?, '', 12)", (doc, doc, doc))
            store._update_meta(db, meta)
            store._insert_fragments(db, meta, fragments)
            store._index(db, doc, "1")
    return store


def paragraph(text, page=3):
    return Fragment("paragraph", page, None, 1, text, section="Контроль учебного узла")


def ask(store, question, **kwargs):
    return answer_question(store, demo_result(2, "anomaly"), question, **kwargs)


@pytest.mark.parametrize(("question", "source"), [
    ("Как снять ТНВД?", "Извлечь топливный насос высокого давления после снятия креплений."),
    ("Как проверить работу ТКР?", "Проверить работу турбокомпрессора на учебном стенде."),
    ("Какой момент протяжки фланца?", "Момент затяжки фланца должен составлять 32 Н·м."),
])
def test_workshop_question_finds_manual_wording(tmp_path, question, source):
    reply = ask(manual(tmp_path, ("РЭ", [paragraph(source)])), question)
    assert reply.disposition == "answer"
    assert [c.excerpt for c in reply.citations] == [source]


def test_refusal_points_to_section_without_asserting_a_value(tmp_path):
    store = manual(tmp_path, ("РЭ", [paragraph("Давление масла контролируют после прогрева.")]))
    reply = ask(store, "Какое давление масла в гидроприводе лебедки?")
    assert (reply.disposition, reply.claims, reply.citations) == ("abstain", [], [])
    assert "РЭ, стр. 3" in reply.message and "Контроль учебного узла" in reply.message


def test_different_values_in_two_manuals(tmp_path):
    store = manual(tmp_path, ("РЭ", [paragraph("Давление масла должно составлять 320 кПа.")]),
                   ("РК", [paragraph("Давление масла должно составлять 360 кПа.", 8)]))
    reply = ask(store, "Какое давление масла?")
    assert reply.disposition == "clarify" and reply.claims == []
    assert "РЭ (стр. 3)" in reply.message and "РК (стр. 8)" in reply.message
    assert "уточните действующий норматив" in reply.message
    assert "320 кПа" in reply.message and "360 кПа" in reply.message


def test_torque_for_adjacent_fastener_does_not_replace_stages(tmp_path):
    steps = ("Болты крепления головки цилиндров затягиваются в три приема. "
             "1 прием – затянуть моментом 30 Н·м. 2 прием – довернуть на 50°. 3 прием – довернуть на 70°.")
    adjacent = "Болты крепления скоб форсунок в головке цилиндров затянуть моментом 12 Н·м."
    store = manual(tmp_path, ("РЭ", [paragraph(steps), paragraph(adjacent, 5)]))
    reply = ask(store, "Какое усилие затяжки болтов головки цилиндров?")
    assert reply.disposition == "answer"
    assert [c.pdf_page for c in reply.citations] == [3]
    assert all(x in reply.citations[0].excerpt for x in ("30 Н·м", "50°", "70°"))


def test_play_does_not_answer_a_clearance_question(tmp_path):
    store = manual(tmp_path, ("РЭ", [paragraph("Осевой люфт насоса должен составлять 0,15 мм.")]))
    reply = ask(store, "Какой зазор насоса?")
    assert (reply.disposition, reply.claims, reply.citations) == ("abstain", [], [])


@pytest.mark.parametrize("other", [
    "Давление масла должно составлять 320,0 кПа.",
    "Давление масла нужно проверить перед работой.",
    "Давление топлива должно составлять 360 кПа.",
    "Давление масла при пуске должно составлять 360 кПа.",
])
def test_agreement_and_incomplete_or_different_parameters(tmp_path, other):
    store = manual(tmp_path, ("РЭ", [paragraph("Давление масла должно составлять 320 кПа.")]),
                   ("РК", [paragraph(other, 8)]))
    assert ask(store, "Какое давление масла?").disposition == "answer"


def test_distinct_tightening_stages_are_not_conflicts(tmp_path):
    def row(stage, torque, page):
        cells = [stage, torque]
        return Fragment("table_row", page, None, 1, " ".join(cells), table_caption="Затяжка фланца",
                        headers=["Проход", "Момент затяжки фланца, Н·м"], cells=cells)

    store = manual(tmp_path, ("РЭ", [row("Предварительная затяжка фланца", "20", 3)]),
                   ("РК", [row("Окончательная затяжка фланца", "60", 8)]))
    assert ask(store, "Какой момент затяжки фланца?").disposition == "answer"


@pytest.mark.parametrize("question", [TRIP, "Допустим ли перегон до базы?"])
@pytest.mark.parametrize("has_risk", [True, False])
def test_trip_requires_risk_for_session_code_and_model(tmp_path, question, has_risk):
    source = "При отказе учебного привода движение запрещается."
    store = manual(tmp_path, ("РЭ", [paragraph(source)]))
    cards = CardSet.model_validate({"cards": {"DEMO_UNCLASSIFIED_SOUND": {
        "title": "Учебный привод", "message": "Проверка привода.", "claims": [
            {"kind": "risk", "query": "отказ учебного привода", "require": ["движение запрещается"],
             "models": [MODEL if has_risk else "ДРУГАЯ"]},
        ],
    }}})
    reply = ask(store, question, cards=cards)
    if has_risk:
        assert reply.disposition == "answer"
        assert [c.kind for c in reply.claims] == ["observation", "risk"]
        assert reply.citations[0].excerpt == source
    else:
        assert (reply.disposition, reply.claims, reply.citations) == ("abstain", [], [])
        assert "До выезда" in reply.message and "РЭ, стр. 3" in reply.message
