"""Выключатель и отсутствие моделей релевантности возвращают прежний точный путь без падения."""

from app.diagnostics import relevance


def test_switch_off_disables_model(monkeypatch):
    monkeypatch.setenv("DIGITAL_MECHANIC_RELEVANCE", "off")
    assert relevance.switched_off()
    assert relevance.active() is None
    assert relevance.startup() == {"status": "disabled", "seconds": 0.0}


def test_empty_model_cache_starts_without_models(monkeypatch, tmp_path):
    monkeypatch.delenv("DIGITAL_MECHANIC_RELEVANCE", raising=False)
    monkeypatch.delenv("DIGITAL_MECHANIC_RERANKER_STARTUP", raising=False)
    monkeypatch.setenv("DIGITAL_MECHANIC_MODEL_CACHE", str(tmp_path))
    relevance.scorer.cache_clear()
    try:
        assert relevance.active() is None
        assert relevance.startup()["status"] == "unavailable"
    finally:
        relevance.scorer.cache_clear()
