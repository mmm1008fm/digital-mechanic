"""Только синтетические источники и подмена локальных моделей."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.questions import question_router
from app.diagnostics import relevance


def test_router_lifespan_warms_before_ready(monkeypatch):
    seen = []
    monkeypatch.setattr(relevance, "startup", lambda: seen.append("warm") or {"status": "ready", "seconds": .1})
    app = FastAPI()
    app.include_router(question_router(None, None, None))
    assert seen == []
    with TestClient(app):
        assert seen == ["warm"]
        assert app.state.manual_relevance["status"] == "ready"


@pytest.mark.parametrize("mode,expected", [("auto", "unavailable"), ("off", "disabled")])
def test_startup_without_models(monkeypatch, mode, expected):
    monkeypatch.setenv("DIGITAL_MECHANIC_RERANKER_STARTUP", mode)
    monkeypatch.setattr(relevance, "scorer", lambda: None)
    assert relevance.startup()["status"] == expected


def test_required_startup_fails_closed(monkeypatch):
    monkeypatch.setenv("DIGITAL_MECHANIC_RERANKER_STARTUP", "required")
    monkeypatch.setattr(relevance, "scorer", lambda: None)
    with pytest.raises(RuntimeError, match="недоступен"):
        relevance.startup()


def test_startup_runs_both_scoring_stages(monkeypatch):
    seen = []
    model = SimpleNamespace(score=lambda q, texts: seen.append((q, texts)) or [1.0])
    monkeypatch.setenv("DIGITAL_MECHANIC_RERANKER_STARTUP", "auto")
    monkeypatch.setattr(relevance, "scorer", lambda: model)
    assert relevance.startup()["status"] == "ready"
    assert len(seen) == 1 and seen[0][1]


def test_warm_inference_error_disables_semantic_scoring(monkeypatch):
    model = relevance.Relevance.__new__(relevance.Relevance)
    model.first = SimpleNamespace(score=lambda *args: (_ for _ in ()).throw(RuntimeError("private/path")))
    monkeypatch.setenv("DIGITAL_MECHANIC_RERANKER_STARTUP", "auto")
    monkeypatch.setattr(relevance, "scorer", lambda: model)
    assert relevance.startup()["status"] == "unavailable"
    assert model.score("Вопрос", ["Источник"]) == [-float("inf")]


def test_scorer_handles_backend_load_error_without_sensitive_text(monkeypatch, caplog):
    from app.diagnostics import relevance_setup

    class BackendError(Exception):
        pass

    def fail(cache):
        raise BackendError("private/path/token")

    monkeypatch.setattr(relevance_setup, "verify", lambda cache: None)
    monkeypatch.setattr(relevance, "Relevance", fail)
    relevance.scorer.cache_clear()
    try:
        assert relevance.scorer() is None
        assert "BackendError" in caplog.text and "private/path/token" not in caplog.text
    finally:
        relevance.scorer.cache_clear()


def test_nonfinite_warm_result_is_not_ready(monkeypatch):
    model = SimpleNamespace(score=lambda *args: [float("nan")])
    monkeypatch.setenv("DIGITAL_MECHANIC_RERANKER_STARTUP", "auto")
    monkeypatch.setattr(relevance, "scorer", lambda: model)
    assert relevance.startup()["status"] == "unavailable"
    assert model.disabled
