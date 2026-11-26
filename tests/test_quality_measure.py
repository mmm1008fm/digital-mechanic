import json
from pathlib import Path

from app.knowledge.registry import KnowledgeStore
from quality.measure_b0 import measure

ROOT = Path(__file__).resolve().parents[1]


def test_measure_reports_denominators_and_no_foreign_hits(tmp_path):
    store = KnowledgeStore(tmp_path / "knowledge.sqlite3")
    store.initialize()
    store.import_manifest(ROOT / "app" / "knowledge" / "demo" / "manifest.json")
    gold = json.loads((ROOT / "quality" / "gold" / "demo-tune.json").read_text(encoding="utf-8"))
    report = measure(store, gold, repeats=1)
    answers = sum(case["expected_disposition"] == "answer" for case in gold["cases"])
    assert report["answers"]["any_at_5"]["of"] == answers
    assert report["answers"]["complete_at_5"]["n"] <= report["answers"]["any_at_5"]["n"]
    assert report["false_applicability"]["n"] == 0
    assert {item["slice"] for item in report["slices"]} >= {"таблицы", "продолжение таблицы", "сканы"}
    assert len(report["rows"]) == len(gold["cases"])
