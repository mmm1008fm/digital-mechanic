import hashlib
import json
import re
from pathlib import Path

import pytest

from app.knowledge.registry import KnowledgeStore

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / "quality" / "gold"
SPLITS = ("tune", "holdout")


def load(split):
    return json.loads((GOLD / f"demo-{split}.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def cases():
    return [case for split in SPLITS for case in load(split)["cases"]]


def test_parts_match_frozen_hashes():
    frozen = (GOLD / "FROZEN.md").read_text(encoding="utf-8")
    for split in SPLITS:
        digest = hashlib.sha256((GOLD / f"demo-{split}.json").read_bytes()).hexdigest()
        assert re.search(rf"`demo-{split}\.json` \| \d+ \| `{digest}`", frozen), split


def test_at_least_thirty_cases_with_all_outcomes(cases):
    assert len(cases) >= 30
    assert len({case["case_id"] for case in cases}) == len(cases)
    for split in SPLITS:
        outcomes = {case["expected_disposition"] for case in load(split)["cases"]}
        assert outcomes == {"answer", "clarify", "abstain"}, split


def test_paraphrases_of_one_fact_stay_in_one_split(cases):
    splits_by_fact = {}
    for case in cases:
        splits_by_fact.setdefault(case["fact_id"], set()).add(case["split"])
    assert all(len(splits) == 1 for splits in splits_by_fact.values())
    assert any(sum(case["fact_id"] == fact for case in cases) >= 3 for fact in splits_by_fact)


def test_evidence_sets_match_outcome(cases):
    for case in cases:
        if case["expected_disposition"] == "answer":
            assert case["evidence_sets"] and all(case["evidence_sets"]), case["case_id"]
            assert case["revisions"], case["case_id"]
        else:
            assert case["evidence_sets"] == [], case["case_id"]
        assert case["critical_errors"], case["case_id"]


def test_norms_have_value_unit_condition(cases):
    norms = [case["expected_norm"] for case in cases if case["expected_norm"]]
    assert len(norms) >= 8
    assert all(norm["value"] and norm["unit"] and norm["condition"] for norm in norms)


def test_evidence_ids_exist_in_their_revision(tmp_path, cases):
    store = KnowledgeStore(tmp_path / "knowledge.sqlite3")
    store.initialize()
    store.import_manifest(ROOT / "app" / "knowledge" / "demo" / "manifest.json")
    for case in cases:
        for evidence_set in case["evidence_sets"]:
            rows = store.evidence(evidence_set)
            assert set(rows) == set(evidence_set), case["case_id"]
            assert {(row["document_id"], row["revision"]) for row in rows.values()} <= {
                tuple(pair) for pair in case["revisions"]
            }


def test_corpus_hashes_match_current_pdfs():
    manifest = json.loads((ROOT / "app" / "knowledge" / "demo" / "manifest.json").read_text(encoding="utf-8"))
    current = {
        f"{entry['document_id']}@{entry['revision']}": hashlib.sha256(
            (ROOT / "app" / "knowledge" / "demo" / entry["file"]).read_bytes()
        ).hexdigest()
        for entry in manifest["documents"]
    }
    for split in SPLITS:
        frozen = load(split)["corpus_sha256"]
        # В корпус могут добавляться документы. Документы эталона меняться не должны.
        assert {key: current.get(key) for key in frozen} == frozen
