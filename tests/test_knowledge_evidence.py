from dataclasses import replace
from pathlib import Path

import pytest

from app.knowledge.evidence import (
    is_supported,
    missing_from,
    recall_at_k,
    stable_evidence_id,
)
from app.knowledge.extract import Fragment, extract_fragments
from app.knowledge.registry import (
    DocumentMeta,
    KnowledgeStore,
    RegistryError,
    evidence_ids_for,
)
from app.knowledge.search import search

DEMO = Path(__file__).resolve().parents[1] / "app" / "knowledge" / "demo"
META_A1 = DocumentMeta("demo-manual-a", "demo-1", "Учебное руководство", ("УЧ-ДВС-А",), "approved")


def fresh_store(path):
    store = KnowledgeStore(path)
    store.initialize()
    store.import_manifest(DEMO / "manifest.json")
    return store


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    return fresh_store(tmp_path_factory.mktemp("kb") / "knowledge.sqlite3")


def find(store, document_id, revision, page, startswith):
    rows = store.fragments(document_id, revision)
    return next(row for row in rows if row["pdf_page"] == page and row["text"].startswith(startswith))


def gasket_set(store):
    """Замена прокладки: шаг 4.3 на странице 7 и окончательный момент на странице 6."""
    step = find(store, "demo-manual-a", "demo-1", 7, "4.3.")
    torque = find(store, "demo-manual-a", "demo-1", 6, "Окончательная затяжка")
    return [step["evidence_id"], torque["evidence_id"]]


def test_same_fragment_same_revision_keeps_id_across_imports(tmp_path):
    first = fresh_store(tmp_path / "one.sqlite3")
    second = fresh_store(tmp_path / "two.sqlite3")
    ids_one = [row["evidence_id"] for row in first.fragments("demo-manual-a", "demo-1")]
    ids_two = [row["evidence_id"] for row in second.fragments("demo-manual-a", "demo-1")]
    assert ids_one == ids_two
    assert len(set(ids_one)) == len(ids_one)


def test_id_does_not_depend_on_position_on_page():
    fragments = extract_fragments(DEMO / "demo-manual-a--demo-1.pdf")
    original = dict(zip(map(id, fragments), evidence_ids_for(META_A1, fragments), strict=True))
    extra = replace(fragments[0], text="Новый абзац, найденный улучшенным разбором.", pdf_page=6, ordinal=0)
    shifted = [*fragments[:20], extra, *fragments[20:]]
    for fragment in fragments:
        fragment.ordinal += 1
    reparsed = dict(zip(map(id, shifted), evidence_ids_for(META_A1, shifted), strict=True))
    assert all(reparsed[key] == value for key, value in original.items())


def test_same_text_in_other_revision_gets_other_id(store):
    one = find(store, "demo-manual-a", "demo-1", 7, "4.1.")
    two = find(store, "demo-manual-a", "demo-2", 7, "4.1.")
    assert one["text"] == two["text"]
    assert one["evidence_id"] != two["evidence_id"]
    assert one["evidence_id"].startswith("demo-manual-a@demo-1:p7:")


def test_duplicate_text_on_one_page_gets_distinct_ids():
    first = stable_evidence_id("d", "r", 1, "paragraph", "Повтор.", 1)
    second = stable_evidence_id("d", "r", 1, "paragraph", "Повтор.", 2)
    assert first != second
    assert stable_evidence_id("d", "r", 1, "paragraph", "  повтор. ") == first


def test_fragments_equal_after_normalization_get_distinct_ids():
    fragments = [
        Fragment("paragraph", 3, None, 0, "Ёмкость  бака."),
        Fragment("paragraph", 3, None, 1, "емкость бака."),
        Fragment("paragraph", 3, None, 2, "Ёмкость  бака."),
    ]
    ids = evidence_ids_for(META_A1, fragments)
    assert len(set(ids)) == 3
    assert ids[0] == stable_evidence_id("demo-manual-a", "demo-1", 3, "paragraph", "Ёмкость бака.")


def test_one_of_two_required_pages_is_not_enough(store):
    step, torque = gasket_set(store)
    sets = [[step, torque]]
    assert not is_supported([step], sets)
    assert not is_supported([torque], sets)
    assert missing_from([step], sets[0]) == [torque]
    assert is_supported([torque, step], sets)


def test_alternative_set_is_enough_alone(store):
    step, torque = gasket_set(store)
    control = find(store, "demo-manual-a", "demo-1", 6, "Контрольная подтяжка")["evidence_id"]
    sets = [[step, torque], [control]]
    assert is_supported([control], sets)
    assert not is_supported([], sets)
    assert not is_supported([step], [[]])


def test_recall_metrics_separate_any_and_complete(store):
    step, torque = gasket_set(store)
    sets = [[step, torque]]
    assert recall_at_k([step, "x", "y"], sets, k=5).any_at_k
    assert not recall_at_k([step, "x", "y"], sets, k=5).complete_at_k
    assert recall_at_k(["x", torque, step], sets, k=3).complete_at_k
    assert not recall_at_k(["x", torque, step], sets, k=2).complete_at_k


def test_b0_finds_complete_gasket_set_in_top5(store):
    ranked = [
        hit.evidence_id
        for hit in search(store, "УЧ-ДВС-А", "замена прокладки головки: окончательная затяжка болтов, момент")
    ]
    assert recall_at_k(ranked, [gasket_set(store)], k=5).complete_at_k


def test_citations_follow_contract_and_reject_unknown(store):
    step, torque = gasket_set(store)
    citations = store.citations([torque, step])
    assert [item["pdf_page"] for item in citations] == [6, 7]
    assert citations[0] == {
        "citation_id": torque,
        "document_id": "demo-manual-a",
        "document_revision": "demo-1",
        "pdf_page": 6,
        "printed_page": "4",
        "excerpt": citations[0]["excerpt"],
    }
    assert "190–210" in citations[0]["excerpt"]
    with pytest.raises(RegistryError):
        store.citations([step, "demo-manual-a@demo-1:p7:0000000000"])


def test_old_schema_is_rebuilt(tmp_path):
    path = tmp_path / "knowledge.sqlite3"
    store = fresh_store(path)
    with store.connect() as database:
        database.execute("PRAGMA user_version = 1")
    store.initialize()
    assert store.fragments("demo-manual-a", "demo-1") == []
    store.import_manifest(DEMO / "manifest.json")
    assert store.fragments("demo-manual-a", "demo-1")
