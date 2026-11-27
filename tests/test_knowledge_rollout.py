import json
import shutil
from pathlib import Path

import pytest

from app.knowledge.registry import KnowledgeStore
from app.knowledge.rollout import ActivationRefused, activate, journal, preflight
from app.knowledge.search import search

DEMO = Path(__file__).resolve().parents[1] / "app" / "knowledge" / "demo"


@pytest.fixture
def setup(tmp_path):
    corpus = tmp_path / "corpus"
    shutil.copytree(DEMO, corpus, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    store = KnowledgeStore(tmp_path / "knowledge.sqlite3")
    store.initialize()
    store.import_manifest(corpus / "manifest.json")
    return store, corpus / "manifest.json"


def final_torque(store):
    hits = search(store, "УЧ-ДВС-А", "окончательная затяжка болтов головки", limit=10)
    return {(hit.revision, value) for hit in hits for value in ("190–210", "200–220") if value in hit.excerpt}


def statuses(manifest):
    data = json.loads(manifest.read_text(encoding="utf-8"))
    return {entry["revision"]: entry["status"] for entry in data["documents"] if entry["document_id"] == "demo-manual-a"}


def test_activation_switches_search_and_keeps_old_citation(setup):
    store, manifest = setup
    old_citation = store.citations([search(store, "УЧ-ДВС-А", "окончательная затяжка")[0].evidence_id])[0]
    assert final_torque(store) == {("demo-1", "190–210")}
    done = activate(store, manifest, "demo-manual-a", "demo-2", actor="моторист", reason="учебная проверка")
    assert done.previous == ["demo-1"]
    assert statuses(manifest) == {"demo-1": "withdrawn", "demo-2": "approved"}
    assert final_torque(store) == {("demo-2", "200–220")}
    assert store.citations([old_citation["citation_id"]]) == [old_citation]
    assert store.document("demo-manual-a", "demo-1").meta.status == "withdrawn"


def test_rollback_returns_previous_revision_and_is_journaled(setup):
    store, manifest = setup
    activate(store, manifest, "demo-manual-a", "demo-2", actor="моторист", reason="новая редакция")
    activate(store, manifest, "demo-manual-a", "demo-1", actor="инженер", reason="откат: ошибка в таблице 4")
    assert final_torque(store) == {("demo-1", "190–210")}
    history = journal(store, "demo-manual-a")
    assert [(item["from_revisions"], item["to_revision"]) for item in history] == [
        (["demo-1"], "demo-2"),
        (["demo-2"], "demo-1"),
    ]
    assert history[1]["reason"] == "откат: ошибка в таблице 4"


def test_status_survives_server_restart_import(setup):
    store, manifest = setup
    activate(store, manifest, "demo-manual-a", "demo-2", actor="моторист", reason="проверка")
    store.import_manifest(manifest)
    assert store.document("demo-manual-a", "demo-2").meta.status == "approved"


def test_activation_refused_for_unknown_or_active_or_broken(setup):
    store, manifest = setup
    with pytest.raises(ActivationRefused):
        activate(store, manifest, "demo-manual-a", "demo-9", actor="a", reason="r")
    with pytest.raises(ActivationRefused):
        activate(store, manifest, "demo-manual-a", "demo-1", actor="a", reason="r")
    Path(store.document("demo-manual-a", "demo-2").path).write_bytes(b"broken")
    assert preflight(store, "demo-manual-a", "demo-2")
    with pytest.raises(ActivationRefused):
        activate(store, manifest, "demo-manual-a", "demo-2", actor="a", reason="r")
    assert statuses(manifest) == {"demo-1": "approved", "demo-2": "under_review"}


def test_preflight_passes_for_clean_revision(setup):
    store, _ = setup
    assert preflight(store, "demo-manual-a", "demo-2") == []
