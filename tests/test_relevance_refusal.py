"""Синтетические проверки общего порога и сохранения области вопроса."""
from types import SimpleNamespace

import pytest

from app.diagnostics import answerability, evidence_validation, manual_blocks, questions, relevance
from app.knowledge import spelling


@pytest.mark.parametrize("score", [float("nan"), float("inf"), -float("inf"), -1.0,
                                   relevance.MIN_RELEVANCE - 0.000001])
def test_literal_evidence_does_not_validate_weak_or_nonfinite_score(monkeypatch, score):
    seen = []
    block = SimpleNamespace(passage="Зазор клапана составляет 0,3 мм.")
    monkeypatch.setattr(relevance, "scorer", lambda: SimpleNamespace(score=lambda *args: [score]))
    monkeypatch.setattr(evidence_validation, "scope_passage", lambda *args: block.passage)
    monkeypatch.setattr(evidence_validation, "validate", lambda *args, **kwargs: seen.append(args) or [])
    assert questions.validated_blocks(None, "УЧ-100", "Какой зазор клапана?", [block]) == []
    assert seen == []


@pytest.mark.parametrize("score", [relevance.MIN_RELEVANCE, relevance.MIN_RELEVANCE + 1])
def test_finite_score_at_threshold_is_eligible(score):
    assert relevance.accepts(score)


@pytest.mark.parametrize("prefix", ["Для ДРУГ-200 ", "При температуре 20 °С "])
def test_semantic_ranking_keeps_engine_and_conditions_before_question_word(monkeypatch, prefix):
    seen = []
    block = SimpleNamespace(statement="Зазор клапана составляет 0,3 мм.",
                            passage="Зазор клапана составляет 0,3 мм.",
                            quote="Зазор клапана составляет 0,3 мм.")
    monkeypatch.setattr(questions, "literal_evidence", lambda *args: [])
    monkeypatch.setattr(spelling, "vocabulary", lambda *args: SimpleNamespace(knows=lambda word: True))
    monkeypatch.setattr(questions, "search", lambda *args: [])
    monkeypatch.setattr(questions, "pages", lambda *args: [])
    monkeypatch.setattr(manual_blocks, "collect", lambda *args: [block])
    monkeypatch.setattr(manual_blocks, "shortlist", lambda blocks, question: blocks)
    monkeypatch.setattr(manual_blocks, "restore_table_rows", lambda store, blocks, *args: blocks)
    monkeypatch.setattr(evidence_validation, "scope_passage", lambda *args: block.passage)
    monkeypatch.setattr(relevance, "scorer", lambda: SimpleNamespace(
        score=lambda question, texts: seen.append(question) or [1.0]))
    monkeypatch.setattr(questions, "validated_blocks", lambda *args, **kwargs: ["accepted"])
    # Проверяется текст для ранжирования; отбор блоков по числам вопроса покрыт отдельными тестами.
    monkeypatch.setattr(questions, "numbers", lambda text: set())
    question = prefix + "какой зазор клапана?"
    assert questions.manual_evidence(None, "УЧ-100", question, [], question) == ["accepted"]
    assert len(seen) == 1
    assert seen[0].startswith(prefix)
    assert "какой зазор клапана?" in seen[0]


def test_semantic_path_does_not_accept_infinite_best_score(monkeypatch):
    block = SimpleNamespace(statement="Зазор клапана составляет 0,3 мм.",
                            passage="Зазор клапана составляет 0,3 мм.",
                            quote="Зазор клапана составляет 0,3 мм.")
    monkeypatch.setattr(questions, "literal_evidence", lambda *args: [])
    monkeypatch.setattr(spelling, "vocabulary", lambda *args: SimpleNamespace(knows=lambda word: True))
    monkeypatch.setattr(questions, "search", lambda *args: [])
    monkeypatch.setattr(questions, "pages", lambda *args: [])
    monkeypatch.setattr(manual_blocks, "collect", lambda *args: [block])
    monkeypatch.setattr(manual_blocks, "shortlist", lambda blocks, question: blocks)
    monkeypatch.setattr(manual_blocks, "restore_table_rows", lambda store, blocks, *args: blocks)
    monkeypatch.setattr(evidence_validation, "scope_passage", lambda *args: block.passage)
    monkeypatch.setattr(relevance, "scorer", lambda: SimpleNamespace(score=lambda *args: [float("inf")]))
    monkeypatch.setattr(questions, "validated_blocks", lambda *args, **kwargs: pytest.fail("Нельзя подтверждать ответ"))
    assert questions.manual_evidence(None, "УЧ-100", "Какой зазор клапана?", [], "зазор клапана") == []


@pytest.mark.parametrize(("question", "source", "accepted"), [
    ("Какой подшипник надёжнее?", "Подшипник А устанавливается на вал.", False),
    ("Какой подшипник надёжнее?", "Подшипник А надёжнее подшипника Б.", True),
    ("Какой подшипник лучше?", "Подшипник А меньше подшипника Б.", False),
    ("Какой подшипник лучше?", "Подшипник А лучше подшипника Б при высокой нагрузке.", True),
    ("Какое давление масла?", "Давление масла составляет 100 кПа.", True),
])
def test_comparison_requires_source_relation(question, source, accepted):
    assert answerability.compatible(question, source)[0] is accepted


def test_shared_evidence_validation_rejects_unsupported_comparison():
    row = dict(evidence_id="synthetic:1", verified=True, kind="paragraph",
               text="Подшипник А устанавливается на вал.")
    store = SimpleNamespace(fragments=lambda *args: [row])
    hit = SimpleNamespace(document_id="synthetic", revision="1", evidence_id="synthetic:1")
    block = SimpleNamespace(hit=hit, statement=row["text"], quote=row["text"])
    assert evidence_validation.validate(store, "УЧ-100", "Какой подшипник лучше?", block,
                                        lambda *args: False) == []
