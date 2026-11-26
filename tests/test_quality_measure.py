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


def test_false_applicability_uses_manifest_not_search_filter(tmp_path):
    import json
    from pathlib import Path

    from app.knowledge.registry import KnowledgeStore
    from quality.measure_b0 import DEMO_MANIFEST, measure

    gold = json.loads((Path(__file__).resolve().parents[1] / "quality" / "gold" / "demo-tune.json").read_text(encoding="utf-8"))
    store = KnowledgeStore(tmp_path / "k.sqlite3")
    store.initialize()
    store.import_manifest(DEMO_MANIFEST)
    # Ошибка статуса в базе: спорная редакция стала подтверждённой в обход манифеста.
    with store.connect() as database:
        database.execute("UPDATE documents SET status = 'approved' WHERE revision = 'demo-2'")
    assert measure(store, gold, repeats=1)["false_applicability"]["n"] > 0


def test_norm_inside_refusal_message_is_critical():
    from quality.measure_b1 import check_case

    case = {"case_id": "X", "group": "unsupported", "expected_disposition": "abstain", "revisions": [], "evidence_sets": []}
    leak = {"disposition": "abstain", "message": "Обычно момент 45 Н·м.", "claims": [], "citations": []}
    reason = {"disposition": "abstain", "message": "Норматив дан только при 80 °C.", "claims": [], "citations": []}
    assert check_case(case, leak)["critical"]
    assert not check_case(case, reason)["critical"]
