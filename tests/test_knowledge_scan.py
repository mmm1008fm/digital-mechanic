import json
from pathlib import Path

import pytest

from app.knowledge.cli import main
from app.knowledge.registry import KnowledgeStore
from app.knowledge.rollout import preflight
from app.knowledge.search import search

DEMO = Path(__file__).resolve().parents[1] / "app" / "knowledge" / "demo"


@pytest.fixture
def store(tmp_path):
    knowledge = KnowledgeStore(tmp_path / "knowledge.sqlite3")
    knowledge.initialize()
    knowledge.import_manifest(DEMO / "manifest.json")
    return knowledge


def scan_rows(store):
    return store.fragments("demo-scan-a", "demo-1")


def row_starting(store, prefix):
    return next(row for row in scan_rows(store) if row["text"].startswith(prefix))


def test_scan_has_no_text_layer_and_uses_ocr(store):
    from pypdf import PdfReader

    assert all(not (page.extract_text() or "").strip() for page in PdfReader(DEMO / "demo-scan-a--demo-1.pdf").pages)
    rows = scan_rows(store)
    assert rows and {row["source"] for row in rows} == {"ocr"}
    assert [(row["pdf_page"], row["printed_page"]) for row in rows][:2] == [(1, "1"), (1, "1")]


@pytest.mark.parametrize(
    ("prefix", "flag"),
    [
        ("Впускной клапан пробки", "буква рядом с цифрой"),
        ("Термостат, начало открытия", "буква рядом с цифрой"),
        ("Термостат, полное открытие", "точка вместо запятой в числе"),
        ("Насос, допустимый люфт вала", "низкая уверенность OCR 0.71"),
    ],
)
def test_suspect_numbers_are_flagged_and_unverified(store, prefix, flag):
    row = row_starting(store, prefix)
    assert flag in json.loads(row["review_flags"])
    assert row["verified"] == 0


def test_clean_ocr_rows_also_wait_for_human_check(store):
    # Высокая уверенность OCR не заменяет сверку: до неё текст скана не выдаётся.
    row = row_starting(store, "Выпускной клапан пробки")
    assert json.loads(row["review_flags"]) == []
    assert row["verified"] == 0
    assert all(hit.document_id != "demo-scan-a" for hit in search(store, "УЧ-ДВС-А", "выпускной клапан пробки", limit=20))
    store.verify(row["evidence_id"], "моторист")
    hits = search(store, "УЧ-ДВС-А", "выпускной клапан пробки", limit=20)
    assert row["evidence_id"] in {hit.evidence_id for hit in hits}


def test_repeated_line_takes_worst_confidence(tmp_path):
    from app.knowledge.extract import extract_fragments

    ocr = tmp_path / "scan.ocr.json"
    line = "Давление в системе не более 0,15 МПа"
    pages = [{"pdf_page": 1, "lines": [{"text": line, "confidence": 0.4}, {"text": ""}, {"text": line, "confidence": 0.99}]}]
    ocr.write_text(json.dumps({"pages": pages}, ensure_ascii=False), encoding="utf-8")
    fragments = [item for item in extract_fragments(DEMO / "demo-scan-a--demo-1.pdf", ocr) if item.pdf_page == 1]
    assert fragments and all(any("низкая уверенность" in flag for flag in item.flags) for item in fragments)


def test_table_continuation_on_scan_keeps_caption(store):
    row = row_starting(store, "Термостат, полное открытие")
    assert row["continued_from_page"] == 1
    assert row["table_caption"].startswith("Таблица 7.")


def test_unverified_numbers_are_excluded_from_search(store):
    hits = search(store, "УЧ-ДВС-А", "температура начала открытия термостата", limit=20)
    assert all("Термостат" not in hit.excerpt for hit in hits)
    markup = search(store, "УЧ-ДВС-А", "температура начала открытия термостата", limit=20, include_unverified=True)
    assert any("8O" in hit.excerpt for hit in markup)


def test_verification_with_correction_keeps_id_and_enters_search(store):
    row = row_starting(store, "Термостат, начало открытия")
    store.verify(row["evidence_id"], "моторист", ["Термостат, начало открытия", "80", "°C", "новый термостат"])
    hits = search(store, "УЧ-ДВС-А", "температура начала открытия термостата")
    assert hits[0].evidence_id == row["evidence_id"]
    assert "Значение: 80; Ед.: °C" in hits[0].excerpt
    assert row["evidence_id"] not in {item["evidence_id"] for item in store.review_queue()}


def test_review_lists_page_links_for_motorist(store, capsys):
    db = store.path
    main(["--db", str(db), "review"])
    out = capsys.readouterr().out
    assert "/api/manuals/demo-scan-a/demo-1/pdf#page=1" in out
    assert "/api/manuals/demo-scan-a/demo-1/pdf#page=2" in out
    queue = store.review_queue()
    assert out.count("\n") == len(queue) >= 4
    assert {row["source"] for row in queue} == {"ocr"}


def test_scan_passes_preflight_with_ocr_text(store):
    assert preflight(store, "demo-scan-a", "demo-1") == []


def test_ocr_file_is_found_next_to_pdf_when_manifest_is_elsewhere(tmp_path):
    manifest = json.loads((DEMO / "manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["documents"]:
        entry["file"] = str(DEMO / entry["file"])
    moved = tmp_path / "manifest.json"
    moved.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    store = KnowledgeStore(tmp_path / "k.sqlite3")
    store.initialize()
    store.import_manifest(moved)
    with store.connect() as database:
        sources = {row["source"] for row in database.execute("SELECT source FROM fragments WHERE document_id = 'demo-scan-a'")}
    assert sources == {"ocr"}
