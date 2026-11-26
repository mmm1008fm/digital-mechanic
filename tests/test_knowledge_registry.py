import shutil
from pathlib import Path

import pytest

from app.knowledge.extract import extract_fragments
from app.knowledge.registry import (
    DocumentMeta,
    DuplicateFile,
    KnowledgeStore,
    RegistryError,
    RevisionConflict,
    sha256_of,
)

DEMO = Path(__file__).resolve().parents[1] / "app" / "knowledge" / "demo"
MANUAL_A1 = DEMO / "demo-manual-a--demo-1.pdf"
META_A1 = DocumentMeta("demo-manual-a", "demo-1", "Учебное руководство", ("УЧ-ДВС-А",), "approved")


@pytest.fixture
def store(tmp_path):
    knowledge = KnowledgeStore(tmp_path / "knowledge.sqlite3")
    knowledge.initialize()
    return knowledge


def rows_by_page(store, page):
    return [row for row in store.fragments("demo-manual-a", "demo-1") if row["pdf_page"] == page]


def test_registry_keeps_hash_model_and_revision(store):
    result = store.import_document(META_A1, MANUAL_A1)
    assert result.outcome == "imported"
    record = store.document("demo-manual-a", "demo-1")
    assert record.sha256 == sha256_of(MANUAL_A1)
    assert record.meta.engine_models == ("УЧ-ДВС-А",)
    assert record.meta.status == "approved"
    assert record.page_count == 7


def test_repeated_import_does_not_duplicate(store):
    first = store.import_document(META_A1, MANUAL_A1)
    second = store.import_document(META_A1, MANUAL_A1)
    assert second.outcome == "unchanged"
    assert second.fragments == first.fragments == len(store.fragments("demo-manual-a", "demo-1"))


def test_manifest_import_is_idempotent(store):
    first = store.import_manifest(DEMO / "manifest.json")
    second = store.import_manifest(DEMO / "manifest.json")
    assert {result.outcome for result in first} == {"imported"}
    assert {result.outcome for result in second} == {"unchanged"}
    assert store.document("demo-manual-a", "demo-2").meta.status == "under_review"
    assert store.document("demo-manual-b", "demo-1").meta.engine_models == ("УЧ-ДВС-Б",)


def test_other_file_under_same_revision_is_rejected(store):
    store.import_document(META_A1, MANUAL_A1)
    with pytest.raises(RevisionConflict):
        store.import_document(META_A1, DEMO / "demo-manual-a--demo-2.pdf")


def test_same_file_under_other_revision_is_rejected(store, tmp_path):
    store.import_document(META_A1, MANUAL_A1)
    copy = tmp_path / "copy.pdf"
    shutil.copy(MANUAL_A1, copy)
    other = DocumentMeta("demo-manual-a", "demo-9", "Копия", ("УЧ-ДВС-А",), "approved")
    with pytest.raises(DuplicateFile):
        store.import_document(other, copy)


def test_meta_requires_model_and_known_status():
    with pytest.raises(RegistryError):
        DocumentMeta("d", "r", "t", (), "approved")
    with pytest.raises(RegistryError):
        DocumentMeta("d", "r", "t", ("М",), "draft")


def test_physical_and_printed_pages_are_separate(store):
    store.import_document(META_A1, MANUAL_A1)
    assert {row["printed_page"] for row in rows_by_page(store, 1)} == {None}
    assert {row["printed_page"] for row in rows_by_page(store, 2)} == {"II"}
    assert {row["printed_page"] for row in rows_by_page(store, 5)} == {"3"}
    session_rule = [row for row in rows_by_page(store, 3) if "диагностическую сессию" in row["text"]]
    assert [(row["pdf_page"], row["printed_page"]) for row in session_rule] == [(3, "1")]


def test_table_row_keeps_headers_unit_and_condition(store):
    store.import_document(META_A1, MANUAL_A1)
    intake = next(row for row in rows_by_page(store, 5) if row["text"].startswith("Впускной клапан"))
    assert intake["kind"] == "table_row"
    assert intake["table_caption"] == "Таблица 3. Тепловые зазоры клапанов"
    assert "Значение: 0,25–0,30" in intake["search_text"]
    assert "Ед.: мм" in intake["search_text"]
    assert "Условие: на холодном двигателе, 20 °C" in intake["search_text"]
    assert intake["continued_from_page"] is None


def test_table_continuation_keeps_context_of_first_page(store):
    store.import_document(META_A1, MANUAL_A1)
    final = next(row for row in rows_by_page(store, 6) if row["text"].startswith("Окончательная затяжка"))
    assert final["kind"] == "table_row"
    assert final["table_caption"] == "Таблица 4. Момент затяжки болтов головки цилиндров"
    assert final["continued_from_page"] == 5
    assert final["printed_page"] == "4"
    assert "Момент: 190–210; Ед.: Н·м; Условие: на холодном двигателе" in final["search_text"]


def test_running_header_and_page_label_are_not_fragments():
    texts = [fragment.text for fragment in extract_fragments(MANUAL_A1)]
    assert not any("УЧЕБНЫЙ МАТЕРИАЛ" in text for text in texts)
    assert "3" not in texts


def test_contents_lines_do_not_become_sections():
    fragments = extract_fragments(MANUAL_A1)
    sections = {fragment.section for fragment in fragments if fragment.pdf_page == 3}
    assert sections == {"1. Общие сведения"}


def test_part_codes_are_kept_exactly():
    page3 = [fragment for fragment in extract_fragments(MANUAL_A1) if fragment.pdf_page == 3]
    codes = {code for fragment in page3 for code in fragment.codes}
    assert codes == {"4090.1002010", "4090.1306010", "4090.1003020"}


def test_near_duplicate_fragments_on_one_page_get_different_ids():
    from app.knowledge.extract import Fragment
    from app.knowledge.registry import evidence_ids_for

    texts = ["Затянуть болты крышки.", "Затянуть  болты крышки.", "ЗАТЯНУТЬ болты крышки."]
    fragments = [Fragment("paragraph", 3, None, index, text) for index, text in enumerate(texts, start=1)]
    assert len(set(evidence_ids_for(META_A1, fragments))) == 3


def test_reimport_restores_missing_stored_copy(store):
    store.import_document(META_A1, MANUAL_A1)
    stored = Path(store.document("demo-manual-a", "demo-1").path)
    stored.unlink()
    assert store.import_document(META_A1, MANUAL_A1).outcome == "unchanged"
    assert sha256_of(stored) == sha256_of(MANUAL_A1)


def test_scan_gets_fragments_when_ocr_file_appears_later(store):
    meta = DocumentMeta("demo-scan-a", "demo-1", "Скан", ("УЧ-ДВС-А",), "approved")
    scan = DEMO / "demo-scan-a--demo-1.pdf"
    assert store.import_document(meta, scan).fragments == 0
    again = store.import_document(meta, scan, DEMO / "demo-scan-a--demo-1.ocr.json")
    assert again.outcome == "imported" and again.fragments > 0
    assert store.import_document(meta, scan, DEMO / "demo-scan-a--demo-1.ocr.json").outcome == "unchanged"


@pytest.mark.parametrize(("document_id", "revision"), [("demo-manual-a", "изм. 3/2021"), ("ЗМЗ-40904.10/40905.10 РЭ", "demo-1")])
def test_slash_in_document_or_revision_is_rejected_at_import(store, document_id, revision):
    meta = DocumentMeta(document_id, revision, "Учебное руководство", ("УЧ-ДВС-А",), "approved")
    with pytest.raises(RegistryError, match="иначе PDF не открыть по ссылке"):
        store.import_document(meta, MANUAL_A1)


def test_schema_change_keeps_a_copy_of_the_old_base(store, capsys):
    store.import_document(META_A1, MANUAL_A1)
    with store.connect() as database:
        database.execute("PRAGMA user_version = 1")
    store.initialize()
    backup = store.path.with_name(f"{store.path.name}.schema-1.bak")
    assert backup.exists()
    assert "прежняя сохранена" in capsys.readouterr().err
    assert store.document("demo-manual-a", "demo-1") is None


def test_cyrillic_degree_sign_is_the_same_unit():
    from app.knowledge.text import terms

    assert terms("при 90 °С") == terms("при 90 °C")


def test_value_line_is_not_a_section_heading(tmp_path):
    from app.knowledge.extract import VALUE_LINE

    assert VALUE_LINE.match("350 кПа при 2000 об/мин")
    assert not VALUE_LINE.match("2.3. Проверка зазоров")
    assert not VALUE_LINE.match("4 Момент затяжки")
