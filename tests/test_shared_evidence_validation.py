"""Синтетические контрасты общего этапа проверки источников ответчика."""

from types import SimpleNamespace

import pytest
from pypdf import PdfWriter

from app.api.questions import manual_answerer
from app.diagnostics import relevance
from app.diagnostics.adapter import demo_result
from app.knowledge import extract
from app.knowledge.registry import DocumentMeta, KnowledgeStore


@pytest.fixture
def source(tmp_path, monkeypatch):
    # Здесь проверяется контракт проверки доказательств. Настоящие локальные
    # модели и извлечение из PDF проверяются отдельным продуктовым replay.
    monkeypatch.setattr(relevance, "scorer", lambda: SimpleNamespace(score=lambda q, texts: [1.0] * len(texts)))
    # Контракт включает перепроверку ответа точного пути; в приложении она по умолчанию выключена.
    monkeypatch.setenv("DIGITAL_MECHANIC_RELEVANCE_EXACT", "check")

    def make(pages):
        pdf = tmp_path / "synthetic.pdf"
        writer = PdfWriter()
        for _ in pages:
            writer.add_blank_page(width=595, height=842)
        writer.write(pdf)
        monkeypatch.setattr(extract, "read_pages", lambda *args: (pages, []))
        store = KnowledgeStore(tmp_path / "knowledge.sqlite3")
        store.initialize()
        store.import_document(DocumentMeta("synthetic", "1", "Синтетика", ("УЧ-100",), "approved"), pdf)
        return store

    return make


def reply(store, question):
    result = demo_result(1, "normal").model_copy(update={"engine_model": "УЧ-100"})
    answerer = manual_answerer(None, fix_typos=False)
    answer = answerer(store, result, question)
    return answer


@pytest.mark.parametrize("detail,expected", [("коленчатого", "abstain"), ("распределительного", "answer")])
def test_subject_modifiers_share_gate(source, detail, expected):
    store = source([[f"Осевой зазор {detail} вала должен быть 0,12–0,22 мм."]])
    assert reply(store, "Какой осевой зазор распределительного вала?").disposition == expected


@pytest.mark.parametrize("model,expected", [("УЧ-200", "abstain"), ("УЧ-100", "answer")])
@pytest.mark.parametrize("page_break", [False, True])
def test_latest_model_heading_scopes_the_norm(source, model, expected, page_break):
    heading = f"ХАРАКТЕРИСТИКИ ДВИГАТЕЛЯ {model}"
    norm = "Момент затяжки болтов корпуса должен быть 65 Н·м."
    pages = [[heading], [norm]] if page_break else [["Общие сведения о крепеже.", heading, norm]]
    assert reply(source(pages), "Какой момент затяжки болтов корпуса?").disposition == expected


@pytest.mark.parametrize("next_page", [False, True])
@pytest.mark.parametrize("condition", ["Измерять только на холодном двигателе.", "Измерять при температуре 18 °С."])
def test_following_condition_keeps_its_own_page(source, condition, next_page):
    norm = "Зазор клапанов должен быть 0,22–0,32 мм."
    pages = [[norm], [condition]] if next_page else [[norm, condition]]
    answer = reply(source(pages), "Какой зазор клапанов?")
    assert answer.disposition == "answer"
    citations = [c for c in answer.citations if condition in c.excerpt]
    assert citations and {c.pdf_page for c in citations} == {2 if next_page else 1}


def test_previous_page_list_introduction_keeps_its_page(source):
    intro = "При температуре двигателя 18 °С установить следующие зазоры:"
    norm = "- зазор клапанов 0,22–0,32 мм;"
    answer = reply(source([[intro], [norm]]), "Какой зазор клапанов?")
    assert answer.disposition == "answer"
    assert any(c.pdf_page == 1 and c.excerpt == intro for c in answer.citations)
    assert any(c.pdf_page == 2 and norm in c.excerpt and intro not in c.excerpt for c in answer.citations)


def test_previous_page_standalone_condition_keeps_its_page(source):
    condition = "Измерять только на холодном двигателе."
    answer = reply(source([[condition], ["Зазор клапанов должен быть 0,22–0,32 мм."]]), "Какой зазор клапанов?")
    assert answer.disposition == "answer"
    assert any(c.pdf_page == 1 and c.excerpt == condition for c in answer.citations)


def test_section_heading_stops_previous_page_condition(source):
    condition = "Измерять только на холодном двигателе."
    answer = reply(source([[condition], ["НОРМАТИВЫ КРЕПЕЖА", "Момент затяжки болтов корпуса должен быть 65 Н·м."]]),
                   "Какой момент затяжки болтов корпуса?")
    assert answer.disposition == "answer"
    assert all(condition not in c.excerpt for c in answer.citations)


def test_new_subject_stops_following_context(source):
    unrelated = "Давление масла измерять при температуре 80 °С."
    answer = reply(source([["Зазор клапанов должен быть 0,22–0,32 мм."], [unrelated]]), "Какой зазор клапанов?")
    assert answer.disposition == "answer"
    assert all(unrelated not in c.excerpt for c in answer.citations)


@pytest.mark.parametrize("operator,expected", [("Номинальная", "abstain"), ("Минимальная", "answer")])
def test_numeric_role_is_not_inferred_from_units(source, operator, expected):
    store = source([[f"{operator} частота вращения коленчатого вала составляет 520 мин-1."]])
    assert reply(store, "Какая минимальная частота вращения коленчатого вала?").disposition == expected


@pytest.mark.parametrize("name,expected", [("четыре", "abstain"), ("пять", "answer")])
def test_explicit_execution_needs_source_support(source, name, expected):
    store = source([[f"Руководство распространяется на двигатель УЧ-100 в исполнении Эко {name}."],
                    ["Зазор клапанов должен быть 0,22–0,32 мм."]])
    assert reply(store, "Какой зазор клапанов у УЧ-100 в исполнении Эко пять?").disposition == expected


@pytest.mark.parametrize("name,expected", [("ЧЕТЫРЕ", "abstain"), ("ПЯТЬ", "answer")])
def test_execution_in_another_section_does_not_prove_local_scope(source, name, expected):
    store = source([["ИСПОЛНЕНИЕ ЭКО ПЯТЬ", "Описание двигателя."],
                    [f"ИСПОЛНЕНИЕ ЭКО {name}", "Зазор клапанов должен быть 0,22–0,32 мм."]])
    assert reply(store, "Какой зазор клапанов в исполнении Эко пять?").disposition == expected


def test_literal_match_cannot_bypass_semantic_rejection(source, monkeypatch):
    store = source([["Зазор клапанов должен быть 0,22–0,32 мм."]])
    monkeypatch.setattr(relevance, "scorer", lambda: SimpleNamespace(score=lambda q, texts: [-1.0] * len(texts)))
    answer = reply(store, "Какой зазор клапанов?")
    assert answer.disposition == "abstain" and not answer.citations


def test_unit_exponent_is_not_an_execution_code(source):
    store = source([["Давление масла на холостом ходу должно быть не ниже 1,0 кгс/см²."]])
    assert reply(store, "Давление масла на холостом ходу в кгс/см2 норма?").disposition == "answer"


@pytest.mark.parametrize("model,expected", [("УЧ-200", "abstain"), ("УЧ-100", "answer")])
def test_measured_card_cannot_bypass_source_scope(source, tmp_path, model, expected):
    store, cards = measured_source(source, tmp_path, [[f"ХАРАКТЕРИСТИКИ ДВИГАТЕЛЯ {model}"]])
    answer = card_reply(store, cards)
    assert answer.disposition == expected
    if expected == "answer":
        assert "выше допуска" in answer.message


def measured_source(source, tmp_path, preceding):
    import json
    norm = "Зазор клапанов должен быть 0,22–0,32 мм."
    store = source([*preceding, [norm], ["Измерять только на холодном двигателе."]])
    cards = tmp_path / "cards.json"
    cards.write_text(json.dumps({
        "engine_model": "УЧ-100", "document_id": "synthetic", "revision": "1",
        "cards": [{"card_id": "clearance", "kind": "norm", "text": norm,
                   "keys": [["зазор"], ["клапан"]],
                   "evidence": [{"pdf_page": len(preceding) + 1, "starts_with": norm}],
                   "norm": {"value": "0,22–0,32", "unit": "мм", "condition": ""}}]
    }, ensure_ascii=False), encoding="utf-8")
    return store, cards


def card_reply(store, cards):
    result = demo_result(1, "normal").model_copy(update={"engine_model": "УЧ-100"})
    answerer = manual_answerer(cards, fix_typos=False)
    question = "Зазор клапанов 0,40 мм, это нормально?"
    answer = answerer(store, result, question)
    return answer


def test_measured_card_adds_following_condition_on_its_page(source, tmp_path):
    store, cards = measured_source(source, tmp_path, [])
    answer = card_reply(store, cards)
    assert answer.disposition == "answer"
    assert any(c.pdf_page == 2 and c.excerpt == "Измерять только на холодном двигателе."
               for c in answer.citations)


@pytest.mark.parametrize("model,expected", [("УЧ-200", "abstain"), ("УЧ-100", "answer")])
def test_anomaly_card_uses_the_common_scope_gate(source, monkeypatch, model, expected):
    from app.diagnostics.assessment import CardSet
    from app.diagnostics import questions
    text = "Риск эксплуатации с увеличенными зазорами ускоряет износ вала."
    store = source([[f"ХАРАКТЕРИСТИКИ ДВИГАТЕЛЯ {model}", text]])
    cards = CardSet.model_validate({"cards": {"SYNTHETIC": {
        "title": "Синтетика", "message": "Синтетика", "claims": [
            {"kind": "risk", "query": "риск эксплуатации с увеличенными зазорами", "require": ["Риск"]}
        ]}}})
    monkeypatch.setattr(questions, "load_cards", lambda: cards)
    result = demo_result(2, "anomaly").model_copy(update={"engine_model": "УЧ-100", "anomaly_code": "SYNTHETIC"})
    answerer = manual_answerer(None, fix_typos=False)
    question = "Почему это опасно?"
    answer = answerer(store, result, question)
    assert answer.disposition == expected


@pytest.mark.parametrize("norm,expected", [
    ("Заправочная вместимость системы смазки составляет 17 л.", "abstain"),
    ("При замене масла вместе с фильтром залить 17 л масла.", "answer"),
    ("При замене масла без фильтра залить 17 л масла.", "abstain"),
])
def test_amount_operation_role(source, norm, expected):
    answer = reply(source([[norm]]), "Сколько литров масла залить при замене вместе с фильтром?")
    assert answer.disposition == expected


@pytest.mark.parametrize("sequences,expected", [
    ("1-3-2-4 1-4-3-2", "abstain"),
    ("1-3-2-4", "answer"),
])
def test_flat_sequences_need_binding(source, sequences, expected):
    answer = reply(source([[f"Порядок работы цилиндров двигателя УЧ-100: {sequences}."]]),
                   "Какой порядок работы цилиндров двигателя УЧ-100?")
    assert answer.disposition == expected


def test_independent_numbered_norm_does_not_inherit_sibling_model(source):
    answer = reply(source([["1. Перед запуском двигателя проверить уровень масла.",
                           "2. Давление масла на холостом ходу должно быть 0,8 МПа.",
                           "3. Для двигателя УЧ-200 давление масла должно быть 0,5 МПа."]]),
                   "Какое давление масла на холостом ходу?")
    assert answer.disposition == "answer"
    assert all("УЧ-200" not in c.excerpt for c in answer.citations)


def test_numbered_norm_keeps_shared_condition(source):
    intro = "При температуре двигателя 20 °С установить следующие зазоры:"
    answer = reply(source([[intro, "1. Зазор клапанов должен быть 0,22–0,32 мм.",
                           "2. Осевой зазор вала должен быть 0,10–0,20 мм."]]), "Какой зазор клапанов?")
    assert answer.disposition == "answer"
    assert any(intro in c.excerpt for c in answer.citations)


def test_unrelated_operation_does_not_qualify_capacity(source):
    answer = reply(source([["Заправочная вместимость системы смазки составляет 17 л. "
                           "При замене масла вместе с фильтром проверить герметичность соединений."]]),
                   "Сколько литров масла залить при замене вместе с фильтром?")
    assert answer.disposition == "abstain"


def test_unspecified_amount_unit_keeps_operation_role(source):
    answer = reply(source([["При замене без фильтра объём масла составляет 17 л."]]),
                   "Сколько масла заливать при замене с фильтром?")
    assert answer.disposition == "abstain"


def test_numbered_norm_keeps_preceding_standalone_condition(source):
    condition = "Измерять только на холодном двигателе."
    store = source([[condition, "1. Зазор клапанов должен быть 0,22–0,32 мм.",
                     "2. Осевой зазор вала должен быть 0,10–0,20 мм."]])
    answer = reply(store, "Какой зазор клапанов?")
    assert answer.disposition == "answer"
    assert any(condition in c.excerpt for c in answer.citations), (answer, [dict(r) for r in store.fragments("synthetic", "1")])


@pytest.mark.parametrize("question", [
    "Сколько масла заливать с фильтром?",
    "Какой объём замены масла с фильтром?",
    "Какой объём замены масла?",
])
def test_amount_role_without_explicit_condition_marker(source, question):
    answer = reply(source([["Заправочная ёмкость системы смазки составляет 19 л."]]), question)
    assert answer.disposition == "abstain"


def test_filter_role_without_explicit_condition_marker(source):
    answer = reply(source([["Объём масла при замене без фильтра составляет 17 л."]]),
                   "Сколько масла заливать с фильтром?")
    assert answer.disposition == "abstain"


def test_filter_role_without_condition_marker_has_positive_pair(source):
    answer = reply(source([["Объём масла при замене с фильтром составляет 17 л."]]),
                   "Сколько масла заливать с фильтром?")
    assert answer.disposition == "answer"


def test_participial_condition_does_not_match_opposite_adjective(source):
    answer = reply(source([["Зазор впускного клапана на холодном двигателе составляет 0,25 мм."]]),
                   "Какой зазор впускного клапана на прогретом двигателе?")
    assert answer.disposition == "abstain"


@pytest.mark.parametrize('detail,expected', [('защитного кожуха', 'answer'), ('топливного насоса', 'abstain')])
def test_nonnumeric_action_requires_the_requested_subject(source, detail, expected):
    store = source([[f'Проверить крепление {detail} покачиванием вручную.']])
    assert reply(store, 'Как проверить крепление защитного кожуха?').disposition == expected


@pytest.mark.parametrize('model,expected', [('УЧ-100', 'answer'), ('УЧ-200', 'abstain')])
def test_nonnumeric_action_keeps_engine_scope(source, model, expected):
    store = source([[f'ДЛЯ ДВИГАТЕЛЯ {model}', 'Очистить сетку фильтра мягкой щеткой.']])
    assert reply(store, 'Как очистить сетку фильтра?').disposition == expected


@pytest.mark.parametrize('action', [False, True])
def test_preceding_condition_on_same_page_is_retained(source, action):
    condition = 'Работать только на холодном двигателе.'
    text = 'Очистить сетку фильтра мягкой щеткой.' if action else 'Зазор клапанов должен быть 0,22–0,32 мм.'
    question = 'Как очистить сетку фильтра?' if action else 'Какой зазор клапанов установить?'
    answer = reply(source([['ПРОВЕРКА ДВИГАТЕЛЯ', condition, text]]), question)
    assert answer.disposition == 'answer'
    assert any(condition in citation.excerpt and citation.pdf_page == 1 for citation in answer.citations)


def test_installation_does_not_answer_replacement(source):
    answer = reply(source([['Установить защитный кожух и закрепить его болтами.']]),
                   'Что менять при повреждении защитного кожуха?')
    assert answer.disposition == 'abstain'


def test_alphabetic_condition_action_row_is_balanced(source):
    text = 'а) повышенная вибрация кронштейна; проверить крепление кронштейна и при необходимости подтянуть болты.'
    answer = reply(source([[text]]), 'Что делать при повышенной вибрации кронштейна?')
    assert answer.disposition == 'answer'
    assert any(text in citation.excerpt for citation in answer.citations)


def test_alpha_label_does_not_hide_an_unclosed_parenthesis(source):
    text = 'а) проверить крепление кожуха вручную (только на остановленном двигателе.'
    assert reply(source([[text]]), 'Как проверить крепление кожуха?').disposition == 'abstain'


def test_temporal_precondition_can_name_another_object(source):
    condition = 'Перед проверкой остановить двигатель.'
    answer = reply(source([['ПРОВЕРКА КРЕПЛЕНИЯ', condition,
                            'Проверить крепление защитного кожуха покачиванием вручную.']]),
                   'Как проверить крепление защитного кожуха?')
    assert answer.disposition == 'answer'
    assert any(condition in citation.excerpt for citation in answer.citations)


def test_unprovided_figure_is_not_a_tightening_order(source):
    answer = reply(source([['Затянуть болты кожуха моментом 35 Н·м в порядке, указанном на рисунке 2.']]),
                   'Какой порядок затяжки болтов кожуха?')
    assert answer.disposition == 'abstain'


@pytest.mark.parametrize("temporal,expected", [("после", "answer"), ("до", "abstain")])
def test_amount_retains_temporal_operation_role(source, temporal, expected):
    store = source([[f"Объём масла {temporal} замены фильтра составляет 17 л."]])
    assert reply(store, "Сколько масла заливать после замены фильтра?").disposition == expected


@pytest.mark.parametrize("inclusion,expected", [("с учётом", "answer"), ("без учёта", "abstain")])
def test_fill_destination_does_not_replace_filter_condition(source, inclusion, expected):
    text = (f"Заправочный объём системы смазки сухого двигателя по метку MAX "
            f"{inclusion} ёмкости фильтра составляет 6,2 л.")
    answer = reply(source([[text]]), "Сколько масла лить в сухой двигатель с фильтром по метку MAX?")
    assert answer.disposition == expected


@pytest.mark.parametrize("state,expected", [("сухого", "answer"), ("", "abstain"), ("заправленного", "abstain")])
def test_amount_requires_explicit_requested_state(source, state, expected):
    text = f"Заправочный объём системы смазки {state} двигателя с учётом фильтра составляет 6,2 л."
    assert reply(source([[text]]), "Сколько масла лить в сухой двигатель с фильтром?").disposition == expected


@pytest.mark.parametrize("fallback_score,expected", [(1.0, "answer"), (-1.0, "abstain")])
def test_invalid_best_candidate_keeps_validation_for_the_next(source, monkeypatch, fallback_score, expected):
    store = source([["Болты корпуса затянуть моментом 45 Н·м в порядке, указанном на рис. 2."],
                    ["НОРМЫ КРЕПЕЖА", "Болты корпуса затянуть моментом 45 Н·м в порядке 1-4-2-3."]])
    monkeypatch.setattr(relevance, "scorer", lambda: SimpleNamespace(
        score=lambda q, texts: [2.0 if "рис." in text else fallback_score for text in texts]))
    answer = reply(store, "Каким моментом и в каком порядке затянуть болты корпуса?")
    assert answer.disposition == expected
    if expected == "answer":
        assert answer.citations and {c.pdf_page for c in answer.citations} == {2}
