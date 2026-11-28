"""Живой прогон эталона на стенде: те же цифры, что в отчётах, и отказ на чужом корпусе."""

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "app" / "knowledge" / "demo"


@pytest.fixture(autouse=True)
def exact_path(monkeypatch):
    # Отчёты в quality/reports сняты на точном пути без моделей релевантности: так же работает CI.
    monkeypatch.setenv("DIGITAL_MECHANIC_RELEVANCE", "off")


def test_live_run_matches_committed_stand_report(tmp_path):
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3")) as client:
        body = client.get("/api/quality/run").json()
    assert body["available"] and "не проверял" in body["scope"]
    for part in body["splits"]:
        report = json.loads((ROOT / "quality" / "reports" / f"stand-b1-demo-{part['split']}.json").read_text(encoding="utf-8"))
        assert part["cases"] == report["cases"]
        for name in ("answer", "clarify", "abstain"):
            assert part["summary"][name] == {key: report["disposition_ok"][name][key] for key in ("n", "of")}
        assert part["summary"]["critical"]["n"] == report["critical_errors"]["n"] == 0
        assert all(row["cited_pages"] for row in part["rows"] if row["got"] == "answer")
        assert all(row["ok"] or row["case_id"] in {"G17", "G25"} for row in part["rows"])


def test_miss_is_shown_with_expected_pages(tmp_path):
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3")) as client:
        rows = client.get("/api/quality/run", params={"split": "holdout"}).json()["splits"][0]["rows"]
    miss = next(row for row in rows if row["case_id"] == "G17")
    assert (miss["expected"], miss["got"], miss["ok"]) == ("answer", "abstain", False)
    assert miss["expected_pages"] and miss["expected_pages"][0]["url"].endswith("#page=4")


def test_run_without_cards_shows_the_gap(tmp_path):
    report = json.loads((ROOT / "quality" / "reports" / "stand-demo-tune.json").read_text(encoding="utf-8"))
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3", cards_path=tmp_path / "no-cards.json")) as client:
        part = client.get("/api/quality/run", params={"split": "tune"}).json()["splits"][0]
    assert part["summary"]["answer"]["n"] == report["disposition_ok"]["answer"]["n"] < 18
    assert part["summary"]["critical"]["n"] == 0


def test_other_corpus_reports_that_gold_is_missing(tmp_path):
    corpus = tmp_path / "corpus"
    shutil.copytree(DEMO, corpus, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    manifest["documents"] = [item for item in manifest["documents"] if item["document_id"] == "demo-manual-b"]
    (corpus / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    with TestClient(create_app(db_path=tmp_path / "s.sqlite3", manuals_manifest=corpus / "manifest.json")) as client:
        body = client.get("/api/quality/run").json()
    assert body == {"available": False, "reason": body["reason"], "splits": []}
    assert "не размечен" in body["reason"]
