"""Синтетические контрасты предмета, размерности и условий исходной нормы."""
import pytest
from app.diagnostics.answerability import compatible, dimensions, grounded_scope
from app.diagnostics.manual_blocks import collect, sentences, without_model
from app.diagnostics.questions import foreign
from app.diagnostics.relevance_setup import verify
from app.knowledge.search import SearchHit


@pytest.mark.parametrize(("question", "source", "accepted"), [
    ("Какой момент затяжки болтов головки?", "Момент затяжки болтов крышки головки составляет 12 Н·м.", False),
    ("Какой момент затяжки болтов головки?", "Момент затяжки болтов головки составляет 80 Н·м.", True),
    ("Какой свободный ход муфты?", "Рабочий ход муфты составляет 18 мм.", False),
    ("Какой свободный ход муфты?", "Свободный ход муфты составляет 3 мм.", True),
    ("Какой объем жидкости?", "Давление жидкости должно быть 10 кПа.", False),
    ("При какой температуре открывается устройство?", "Ход клапана достигает 8 мм при температуре 95 °С.", False),
    ("Какие обороты минимальные?", "Увеличить частоту с минимальных оборотов до 1600 мин-1.", False),
    ("Сколько жидкости заливать?", "Количество для перехода от метки А до метки Б составляет 3 л.", False),
    ("Сколько жидкости нужно от метки А до метки Б?", "Количество для перехода от метки А до метки Б составляет 3 л.", True),
    ("Какой момент затяжки крепежа?", "Винты затянуть моментом 40 Н·м.", True),
    ("Как затянуть гайку?", "Затянуть болт при удерживании гайки моментом 20 Н·м.", False),
    ("Каким моментом завернуть пробку головки?", "Затянуть болты головки моментом 50 Н·м.", False),
    ("Какая номинальная частота?", "Минимальная частота 500 мин-1.", False),
    ("Сколько масла нужно?", "Давление масла 300 кПа.", False),
    ("При какой температуре срабатывает устройство?", "Повернуть вал устройства на угол 90°.", False),
])
def test_quantity_and_relation(question, source, accepted):
    assert compatible(question, source)[0] is accepted


@pytest.mark.parametrize(("text", "kind"), [
    ("82±2ºС", "temperature"), ("100Н·м", "torque"), ("0,3МПа", "pressure"),
    ("550…650 мин–1", "frequency"), ("25 л", "volume"), ("3,2 мм", "length"),
    ("90°", "angle"),
])
def test_unit_grammar(text, kind):
    assert kind in dimensions(text, units_only=True)


def test_scope_is_an_explicit_nominal_qualifier():
    known = {"момент", "затяжки", "болтов", "корпуса", "машины"}
    assert not grounded_scope("Какой момент затяжки болтов корпуса стиральной машины?", known.__contains__)
    assert grounded_scope("Каким моментом крутить болтов?", known.__contains__)


def test_model_alias_is_removed_without_removing_values():
    assert "536" not in without_model("ЯМЗ-536: какой зазор 0,4 мм?", "ЯМЗ-536.10")
    assert "0,4" in without_model("ЯМЗ-536: какой зазор 0,4 мм?", "ЯМЗ-536.10")


def hit():
    return SearchHit(1, "synthetic:1", "УЧ-100", "synthetic", "1", 7, "5", "paragraph", None, None, "", 0)


def row(text, ordinal=1, kind="paragraph"):
    return dict(evidence_id=f"synthetic:{ordinal}", kind=kind, verified=1, text=text,
                ordinal=ordinal, section=None, table_caption=None, headers="[]", cells="[]")


def blocks(*rows):
    return collect([(hit(), rows[0], list(rows))], foreign, "УЧ-100")


def test_full_source_keeps_both_pump_variants_and_force():
    source = "При усилии 40 Н прогиб ремня насоса исполнения А должен быть 7–10 мм, исполнения Б 12–15 мм. Измерять при холодном двигателе."
    result = blocks(row(source))
    assert result and all(b.quote == source for b in result)
    assert all("40 Н" in b.quote and "Б 12–15" in b.quote and "холодном" in b.quote for b in result)


def test_incomplete_source_condition_is_not_presented_as_full_norm():
    assert not blocks(row("Момент затяжки 40 Н·м. Проверять только при"))


def test_inline_section_boundary_keeps_complete_previous_section():
    text = "ПРОВЕРКА УЗЛА Давление должно быть 30 кПа. РЕМОНТ ДРУГОГО УЗЛА Необходимо обратиться в специализирован-"
    result = blocks(row(text))
    assert result
    assert all(b.quote == "ПРОВЕРКА УЗЛА Давление должно быть 30 кПа." for b in result)
    assert all(b.statement in b.quote for b in result)


def test_context_on_page_does_not_override_engine_scope():
    assert not blocks(row("Для УЧ-200 момент затяжки составляет 180 Н·м."))


def test_page_model_header_applies_to_unnamed_statement():
    assert not blocks(row("ХАРАКТЕРИСТИКИ ДВИГАТЕЛЯ УЧ–200", kind="heading"),
                      row("Минимальная частота составляет 500 мин-1.", 2))


def test_lowercase_page_continuation_cannot_supply_a_norm():
    result = blocks(row("давлением 300 кПа. Перед разборкой выключить двигатель."))
    assert result and all("300" not in b.quote for b in result)


def test_inline_list_keeps_introduction_with_quantity_operator():
    result = blocks(row("Протереть узел. Частота вращения, мин-1: - минимальная 500; - максимальная 2000."))
    statement = next(b.statement for b in result if "500" in b.statement)
    assert statement.startswith("Частота вращения") and "максимальная" in statement


def test_sentences_are_not_cut_by_length():
    long = "Давление " + "проверять " * 100 + "только при температуре 80 °С."
    assert sentences(long) == [long]


def test_missing_model_fails_closed(tmp_path):
    with pytest.raises(FileNotFoundError):
        verify(tmp_path)


def test_action_subject_survives_operation_noun():
    from app.diagnostics.answerability import compatible
    assert not compatible(
        "С каким моментом закручивать пробки корпуса при сборке?",
        "Произвести затяжку болтов крепления корпуса в два этапа: затянуть болты моментом 50 Н·м.",
    )[0]


def test_explicit_variant_does_not_apply_to_base_engine():
    assert foreign("УЧ-100", "Характеристики двигателей УЧ-100-10, УЧ-100-20")
    assert not foreign("УЧ-100", "Характеристики двигателей УЧ-100, УЧ-100-20")


def test_foreign_first_instruction_does_not_scope_whole_page():
    rows = [row("Для двигателя УЧ-200 давление 500 кПа.", 0),
            row("Зазор клапанов устанавливать 0,2–0,3 мм на холодном двигателе.", 1)]
    result = blocks(*rows)
    assert any("0,2–0,3" in block.statement for block in result)


def test_nominal_opening_temperature_does_not_require_flat_subject_chain():
    assert compatible(
        "При какой температуре открывается терморегулятор?",
        "Температура начала открытия основного клапана терморегулятора должна быть 80±2 °С.",
    )[0]


def test_nested_operation_does_not_turn_nut_into_stud():
    assert not compatible(
        "Какой момент затяжки шпилек корпуса?",
        "Проверить момент затяжки гаек шпилек корпуса, который должен быть 70–90 Н·м.",
    )[0]
    assert compatible(
        "Какой момент затяжки шпилек корпуса?",
        "Завернуть шпильки корпуса моментом 8–12 Н·м.",
    )[0]


@pytest.mark.parametrize("intro", [
    "Перед затяжкой нанести метки на торцы крепежа: ",
    "Установить шайбу, ",
])
def test_numeric_action_uses_its_local_subject(intro):
    assert compatible("Какой момент затяжки болтов корпуса?",
                      intro + "затянуть болты корпуса моментом 45,5 Н·м.")[0]
    assert not compatible("Какой момент затяжки болтов корпуса?",
                          intro + "затянуть гайки корпуса моментом 45,5 Н·м.")[0]


def test_reranker_scores_tail_windows_without_mixing_candidates():
    import numpy as np
    from types import SimpleNamespace
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel
    from tokenizers.pre_tokenizers import Whitespace
    from app.diagnostics.relevance import CrossEncoder

    model = CrossEncoder.__new__(CrossEncoder)
    model.batch_size = 3
    model.max_length, model.stride = 8, 2
    model.tokenizer = Tokenizer(WordLevel({"[UNK]": 0, "<pad>": 1, "q": 2, "noise": 3, "norm": 4},
                                         unk_token="[UNK]"))
    model.tokenizer.pre_tokenizer = Whitespace()
    model.query_tokenizer = Tokenizer.from_str(model.tokenizer.to_str())
    model.tokenizer.enable_truncation(max_length=8, stride=2, strategy="only_second")
    model.tokenizer.no_padding()
    model.session = SimpleNamespace(
        get_inputs=lambda: [SimpleNamespace(name=name) for name in ("input_ids", "attention_mask", "token_type_ids")],
        run=lambda _, batch: [np.array([[1.0 if 4 in row else -1.0] for row in batch["input_ids"]])])
    assert model.score("q", ["noise " * 30 + "norm", "noise " * 20, "norm"]) == [1.0, -1.0, 1.0]
    assert model.score("q", []) == []
    assert model.score("q", ["noise " * 300]) == [-float("inf")]
    assert model.score("q " * 20 + "norm", ["noise " * 20]) == [-float("inf")]
    seen = []
    model.session.run = lambda _, batch: seen.extend(batch["input_ids"].tolist()) or [np.zeros((len(batch["input_ids"]), 1))]
    model.score("q norm", ["noise " * 20])
    assert seen and all(row[:2] == [2, 4] for row in seen)
    model.batch_size = 1
    model.session.run = lambda _, batch: [np.array([[len(row)] for row in batch["input_ids"]])]
    assert model.score("q", ["norm"])[0] == model.score("q", ["norm", "noise " * 20])[0] == 2.0


def test_following_measurement_conditions_are_transitive():
    result = blocks(row("Перед проверкой повернуть вал при выключенном двигателе.", 0),
                    row("Зазор клапанов должен быть 0,2–0,3 мм при остановленном двигателе.", 1),
                    row("Проверять зазор на холодном двигателе, при температуре 20 °С. Для настройки:", 2))
    quoted = [b.quote for b in result if "0,2–0,3" in b.statement]
    assert quoted and all("холодном" in quote and "20 °С" in quote for quote in quoted)


def test_figure_position_does_not_hide_wrong_attachment():
    assert not compatible(
        "Как затянуть болты корпуса?",
        "Затянуть болты (7) крепления рамки моментом 20 Н·м.",
    )[0]


def test_table_model_header_excludes_unlisted_base_model():
    result = blocks(row("Параметры УЧ-100-10 УЧ-100-20", 2),
                    row("Заправочный объем 15 18 л.", 3, kind="table_row"))
    assert not any("15" in b.statement for b in result)


def test_numbered_fastener_requires_named_referent_in_source():
    assert not compatible("Как затянуть болты корпуса?", "Затянуть болты (2) моментом 20 Н·м.")[0]
    assert compatible("Как затянуть болты корпуса?", "Затянуть болты (2) корпуса моментом 20 Н·м.")[0]


def test_part_number_does_not_cancel_variant_header():
    result = blocks(row("Параметры УЧ-100-10 УЧ-100-20", 2),
                    row("Установить агрегат УЧ-100-10 с номером 100.1201010 при сборке.", 3),
                    row("Заправочный объем 15 л.", 4))
    assert not any("15" in b.statement for b in result)


def test_firing_sequence_does_not_answer_a_torque_question():
    assert not compatible("Какой момент затяжки болтов корпуса?",
                          "Проверять механизм в порядке 1-3-2-4 на холодном двигателе.")[0]


def test_columnar_first_row_keeps_single_variant_scope():
    assert not blocks(row("Параметры       УЧ-200 Температура 150 °С.", 0),
                      row("Заправочный объем 15 л.", 1))


def test_risk_prohibition_does_not_require_numeric_measurement():
    assert compatible("Можно работать при сигнале аварийного давления?",
                      "Не допускается работа при сигнале аварийного давления.", require_measure=False)[0]


def test_spelling_keeps_known_russian_verb_without_changing_later_fix(monkeypatch):
    from types import SimpleNamespace
    from app.api import questions as api
    from app.diagnostics.models import Answer
    observed = []
    monkeypatch.setattr(api, "correct_question", lambda *args: (
        "Сколько масла слить в двигатле?", [("лить", "слить")]))
    monkeypatch.setattr(api, "measured_verdict", lambda *args: None)
    def capture(store, result, question, compose, **options):
        observed.append(question)
        return Answer(result_id="synthetic", disposition="abstain", message="Нет данных.", claims=[], citations=[])
    monkeypatch.setattr(api, "answer_question", capture)
    answer = api.manual_answerer(None)(None, SimpleNamespace(engine_model="УЧ-100", result_id="synthetic"),
                                      "Сколько масла лить в двигатле?")
    assert observed == ["Сколько масла лить в двигатле?"]
    assert answer.message == "Нет данных."


def test_spelling_reports_unreverted_change_when_token_count_differs(monkeypatch):
    from types import SimpleNamespace
    from app.api import questions as api
    from app.diagnostics.models import Answer
    monkeypatch.setattr(api, "correct_question", lambda *args: ("Сколько масла слить?", [("лить", "слить")]))
    monkeypatch.setattr(api, "measured_verdict", lambda *args: None)
    monkeypatch.setattr(api, "answer_question", lambda store, result, question, compose:
                        Answer(result_id="synthetic", disposition="abstain", message=question, claims=[], citations=[]))
    answer = api.manual_answerer(None)(None, SimpleNamespace(engine_model="УЧ-100", result_id="synthetic"),
                                      "Сколько масла лить сюда?")
    assert answer.message.startswith("Вопрос понят как:")


def test_equipment_characteristics_do_not_scope_following_norm():
    result = blocks(row("ХАРАКТЕРИСТИКИ УЧ-100", 0, kind="heading"),
                    row("Компрессор производительностью 350 л/мин для УЧ-200 и УЧ-300.", 1),
                    row("Заправочный объем системы смазки составляет 17 л.", 2))
    assert any("17 л" in block.statement for block in result)
