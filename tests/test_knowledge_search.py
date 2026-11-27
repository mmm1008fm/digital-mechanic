from pathlib import Path

import pytest

from app.knowledge.registry import KnowledgeStore
from app.knowledge.search import applicable_revisions, build_match, search
from app.knowledge.text import terms

DEMO = Path(__file__).resolve().parents[1] / "app" / "knowledge" / "demo"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    knowledge = KnowledgeStore(tmp_path_factory.mktemp("kb") / "knowledge.sqlite3")
    knowledge.initialize()
    knowledge.import_manifest(DEMO / "manifest.json")
    return knowledge


def top(store, model, query, **options):
    return search(store, model, query, **options)


def test_neighbor_modification_is_filtered_before_ranking(store):
    hits = top(store, "УЧ-ДВС-А", "окончательная затяжка болтов головки 170–180", limit=50)
    assert hits
    assert {hit.document_id for hit in hits} == {"demo-manual-a"}
    assert all("170–180" not in hit.excerpt for hit in hits)


def test_under_review_revision_is_excluded_by_default(store):
    hits = top(store, "УЧ-ДВС-А", "окончательная затяжка болтов головки", limit=50)
    assert {hit.revision for hit in hits} == {"demo-1"}
    assert any("190–210" in hit.excerpt for hit in hits)
    assert not any("200–220" in hit.excerpt for hit in hits)


def test_under_review_revision_can_be_searched_for_markup(store):
    hits = top(store, "УЧ-ДВС-А", "окончательная затяжка", limit=50, statuses=("approved", "under_review"))
    assert {hit.revision for hit in hits} == {"demo-1", "demo-2"}


def test_explicit_revision_list_narrows_candidates(store):
    hits = top(
        store, "УЧ-ДВС-А", "окончательная затяжка", limit=50,
        statuses=("approved", "under_review"), revisions=[("demo-manual-a", "demo-2")],
    )
    assert {hit.revision for hit in hits} == {"demo-2"}


def test_unknown_model_returns_nothing(store):
    assert top(store, "УЧ-ДВС-В", "окончательная затяжка") == []
    assert applicable_revisions(store, "УЧ-ДВС-В").revisions == []


def test_revision_conflict_is_visible(store):
    both = applicable_revisions(store, "УЧ-ДВС-А", statuses=("approved", "under_review"))
    assert both.conflicting_documents == ["demo-manual-a"]
    assert applicable_revisions(store, "УЧ-ДВС-А").conflicting_documents == []


@pytest.mark.parametrize(
    "query",
    ["зазор впускного клапана", "зазоры впускных клапанов", "какой зазор у впускного клапана?"],
)
def test_russian_word_forms_find_table_row(store, query):
    first = top(store, "УЧ-ДВС-А", query)[0]
    assert first.kind == "table_row"
    assert first.excerpt.startswith("Таблица 3.")
    assert "Впускной клапан" in first.excerpt
    assert (first.pdf_page, first.printed_page) == (5, "3")


@pytest.mark.parametrize("unit", ["Н·м", "Нм", "н*м", "ньютон-метрах"])
def test_torque_unit_spellings_match(store, unit):
    first = top(store, "УЧ-ДВС-А", f"окончательный момент {unit}")[0]
    assert "Окончательная затяжка" in first.excerpt
    assert first.pdf_page == 6


@pytest.mark.parametrize("unit", ["кгс/см²", "кгс/см2", "кПа", "килопаскалей"])
def test_pressure_unit_spellings_match(store, unit):
    first = top(store, "УЧ-ДВС-А", f"давление масла {unit}")[0]
    assert "100 кПа (1,0 кгс/см²)" in first.excerpt


def test_units_normalize_to_same_term():
    assert terms("190 Н·м") == terms("190 Нм") == terms("190 ньютон-метров")
    assert terms("1,0 кгс/см²") == terms("1,0 кгс/см2")


def test_close_part_code_does_not_match(store):
    exact = top(store, "УЧ-ДВС-А", "прокладка 4090.1003020")
    assert exact and all("4090.1003020" in hit.excerpt for hit in exact)
    assert top(store, "УЧ-ДВС-А", "прокладка 4091.1003020") == []


def test_headings_are_not_returned_as_evidence(store):
    hits = top(store, "УЧ-ДВС-А", "давление масла", limit=50)
    assert all(hit.kind != "heading" for hit in hits)


def test_ranked_evidence_ids_are_reproducible(store):
    first = [hit.evidence_id for hit in top(store, "УЧ-ДВС-А", "момент затяжки", limit=10)]
    second = [hit.evidence_id for hit in top(store, "УЧ-ДВС-А", "момент затяжки", limit=10)]
    assert first == second
    assert [hit.rank for hit in top(store, "УЧ-ДВС-А", "момент затяжки", limit=10)] == list(range(1, 11))[: len(first)]


def test_empty_query_returns_nothing(store):
    assert build_match("как и что?") is None
    assert top(store, "УЧ-ДВС-А", "как и что?") == []


def test_reindex_keeps_results(store):
    before = [hit.evidence_id for hit in top(store, "УЧ-ДВС-А", "зазор клапана")]
    assert store.reindex() > 0
    assert [hit.evidence_id for hit in top(store, "УЧ-ДВС-А", "зазор клапана")] == before


def test_contents_lines_are_not_evidence(store):
    hits = top(store, "УЧ-ДВС-А", "замена прокладки головки цилиндров", limit=50)
    assert hits
    assert all(hit.kind not in ("heading", "toc") for hit in hits)
    assert all("........" not in hit.excerpt for hit in hits)
