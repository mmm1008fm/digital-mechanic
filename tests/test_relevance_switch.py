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


def test_models_are_not_loaded_when_memory_is_short(monkeypatch):
    from app.diagnostics import relevance

    monkeypatch.setattr(relevance, "free_memory_mb", lambda: [8000, 1200])
    assert relevance.enough_memory() is False
    monkeypatch.setattr(relevance, "free_memory_mb", lambda: [8000, 4000])
    assert relevance.enough_memory() is True
    monkeypatch.setattr(relevance, "free_memory_mb", lambda: [])
    assert relevance.enough_memory() is True
    monkeypatch.setenv("DIGITAL_MECHANIC_RELEVANCE_MIN_FREE_MB", "500")
    monkeypatch.setattr(relevance, "free_memory_mb", lambda: [600])
    assert relevance.enough_memory() is True
    relevance.scorer.cache_clear()
    monkeypatch.setenv("DIGITAL_MECHANIC_RELEVANCE_MIN_FREE_MB", "10000000")
    monkeypatch.setattr(relevance, "free_memory_mb", lambda: [600])
    assert relevance.scorer() is None
    relevance.scorer.cache_clear()
