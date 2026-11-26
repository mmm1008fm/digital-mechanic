import json
import shutil
from pathlib import Path

import pytest

from app.knowledge import extract
from app.knowledge.cli import main
from app.knowledge.demo import b0_probe
from app.knowledge.extract import extract_document, extract_fragments, page_lines
from app.knowledge.registry import (
    DocumentMeta,
    KnowledgeStore,
    RegistryError,
    evidence_ids_for,
)
from app.knowledge.search import search
from app.knowledge.text import terms

DEMO = Path(__file__).resolve().parents[1] / "app" / "knowledge" / "demo"
META = DocumentMeta("synthetic-manual", "r1", "Синтетическое руководство", ("УЧ-ДВС-А",), "approved")
needs_pdftotext = pytest.mark.skipif(shutil.which("pdftotext") is None, reason="нет pdftotext (poppler-utils)")

UPRIGHT = "BT /F1 12 Tf 72 760 Td (Upright synthetic page. Oil pressure 400 kPa.) Tj ET"
# Текст повёрнут на 90°: pypdf в режиме layout его пропускает и отдаёт только номер страницы.
ROTATED = (
    "BT /F1 12 Tf 0 1 -1 0 300 100 Tm (Rotated synthetic page. Valve clearance 0.25 mm.) Tj ET "
    "BT /F1 12 Tf 560 40 Td (2) Tj ET"
)
ONLY_NUMBER = "BT /F1 12 Tf 290 40 Td (4) Tj ET"


def make_pdf(path: Path, pages: list[str]) -> Path:
    """Минимальный PDF со шрифтом Helvetica: одна строка операторов на страницу."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for content in pages:
        number = len(objects) + 1
        kids.append(f"{number} 0 R")
        objects.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {number + 1} 0 R >>"
        )
        objects.append(f"<< /Length {len(content)} >>\nstream\n{content}\nendstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    body = b"%PDF-1.4\n"
    offsets = []
    for number, item in enumerate(objects, start=1):
        offsets.append(len(body))
        body += f"{number} 0 obj\n{item}\nendobj\n".encode("latin-1")
    table = "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    body += (
        f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}"
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{len(body)}\n%%EOF\n"
    ).encode("latin-1")
    path.write_bytes(body)
    return path


@pytest.fixture
def manual(tmp_path):
    return make_pdf(tmp_path / "manual.pdf", [UPRIGHT, ROTATED, "", ONLY_NUMBER])


@pytest.fixture
def store(tmp_path):
    knowledge = KnowledgeStore(tmp_path / "knowledge.sqlite3")
    knowledge.initialize()
    return knowledge


@pytest.fixture
def no_pdftotext(monkeypatch):
    monkeypatch.setattr(extract.shutil, "which", lambda program: None)


def fake_pages(monkeypatch, pages):
    monkeypatch.setattr(extract, "read_pages", lambda path, extractor="pypdf": (pages, []))


@needs_pdftotext
def test_page_without_pypdf_text_is_read_by_pdftotext(manual):
    extraction = extract_document(manual)
    assert extraction.page_count == 4
    assert extraction.fallback_pages == [2]
    assert extraction.empty_pages == [3, 4]
    rotated = [fragment for fragment in extraction.fragments if fragment.pdf_page == 2]
    assert [(fragment.text, fragment.printed_page) for fragment in rotated] == [
        ("Rotated synthetic page. Valve clearance 0.25 mm.", "2")
    ]


def test_page_that_pypdf_read_by_half_is_read_by_pdftotext(manual, monkeypatch):
    full = ["Upright synthetic page. Oil pressure 400 kPa.", "Coolant temperature 90 C. Belt deflection 10 mm."]
    monkeypatch.setattr(extract, "pdftotext_lines", lambda path: [full + ["Valve clearance 0.25 mm."], full[:1], [], []])
    pages, fallback = extract.read_pages(manual)
    assert pages[0] == full + ["Valve clearance 0.25 mm."]
    assert pages[1] == full[:1]
    assert fallback == [1, 2]
    monkeypatch.setattr(extract, "pdftotext_lines", lambda path: [full[:1] + ["Checked."], [], [], []])
    assert extract.read_pages(manual)[1] == []


def test_page_with_scattered_lines_counts_as_lost():
    reserve = ["Давление масла 400 кПа"]
    assert extract._lost(["Давление" + " " * 500 + "масла"], reserve)
    assert not extract._lost(["Давление масла 400 кПа"], reserve)
    assert not extract._lost(["Давление" + " " * 500 + "масла"], ["7"])


def test_missing_pdftotext_leaves_page_empty_and_import_reports_it(manual, store, no_pdftotext, capsys):
    result = store.import_document(META, manual)
    assert (result.outcome, result.fragments) == ("imported", 1)
    assert (result.pages, result.empty_pages, result.fallback_pages) == (4, 3, 0)
    again = store.import_document(META, manual)
    assert (again.outcome, again.pages, again.empty_pages) == ("unchanged", 4, 3)

    manifest = manual.with_name("manifest.json")
    entry = {"document_id": "synthetic-manual", "revision": "r1", "title": "Синтетика", "engine_models": ["УЧ-ДВС-А"]}
    manifest.write_text(json.dumps({"documents": [{**entry, "status": "approved", "file": manual.name}]}), "utf-8")
    main(["--db", str(store.path), "import", str(manifest)])
    output = capsys.readouterr().out
    assert "страниц 4, без текста 3, прочитано запасным извлекателем 0" in output
    assert "pdftotext (poppler-utils) не найден" in output


@needs_pdftotext
def test_fallback_keeps_ids_of_pages_read_before(manual, monkeypatch):
    with_fallback = extract_fragments(manual)
    ids = dict(zip(evidence_ids_for(META, with_fallback), with_fallback, strict=True))
    monkeypatch.setattr(extract.shutil, "which", lambda program: None)
    before = extract_fragments(manual)
    assert before and set(evidence_ids_for(META, before)) < set(ids)


@needs_pdftotext
def test_manifest_can_choose_pdftotext_for_whole_document(manual, store):
    manifest = manual.with_name("manifest.json")
    entry = {"document_id": "synthetic-manual", "revision": "r1", "title": "Синтетика", "engine_models": ["УЧ-ДВС-А"]}
    manifest.write_text(
        json.dumps({"documents": [{**entry, "status": "approved", "file": manual.name, "extractor": "pdftotext"}]}),
        "utf-8",
    )
    [result] = store.import_manifest(manifest)
    assert (result.fragments, result.empty_pages, result.fallback_pages) == (2, 2, 0)
    assert {row["pdf_page"] for row in store.fragments("synthetic-manual", "r1")} == {1, 2}


def test_chosen_pdftotext_falls_back_to_pypdf_when_absent(manual, no_pdftotext):
    extraction = extract_document(manual, "pdftotext")
    assert [fragment.pdf_page for fragment in extraction.fragments] == [1]
    assert extraction.fallback_pages == [1]


def test_unknown_extractor_is_rejected(manual, store):
    with pytest.raises(RegistryError, match="извлекатель"):
        store.import_document(META, manual, extractor="ocr")


def test_page_count_is_number_of_pdf_pages(manual, store, no_pdftotext):
    store.import_document(META, manual)
    assert store.document("synthetic-manual", "r1").page_count == 4
    assert len(page_lines(manual)) == 4


def test_page_left_empty_by_running_line_does_not_break(manual, monkeypatch):
    fake_pages(monkeypatch, [["7"], ["7"], ["Проверьте уровень масла.", "7"], []])
    extraction = extract_document(manual)
    assert [(fragment.pdf_page, fragment.text) for fragment in extraction.fragments] == [(3, "Проверьте уровень масла.")]
    assert extraction.empty_pages == [1, 2, 4]


def test_unlabeled_parameter_table_is_split_by_parameter(manual, store, monkeypatch):
    table = [
        "Параметр                          Значение",
        "Давление масла в системе",
        "смазки, кПа:",
        "- при номинальной частоте         400-600",
        "- на холостом ходу, не менее      100",
        "Зазор в клапанах, мм              0,25-0,30",
        "Порядок работы цилиндров          1-3-4-2",
    ]
    prose = ["Проверьте уровень масла щупом.", "Долейте масло до метки   2", "Запустите двигатель."]
    fake_pages(monkeypatch, [table, prose])
    assert [fragment.text for fragment in extract_fragments(manual)] == [
        "Параметр                          Значение",
        (
            "Давление масла в системе смазки, кПа: - при номинальной частоте         400-600 "
            "- на холостом ходу, не менее      100"
        ),
        "Зазор в клапанах, мм              0,25-0,30",
        "Порядок работы цилиндров          1-3-4-2",
        "Проверьте уровень масла щупом. Долейте масло до метки   2 Запустите двигатель.",
    ]
    store.import_document(META, manual)
    assert search(store, "УЧ-ДВС-А", "зазор в клапанах")[0].excerpt == "Зазор в клапанах, мм              0,25-0,30"


def test_rows_of_known_table_without_caption_are_not_split(manual, monkeypatch):
    header = "Наименование соединения          Момент, Н·м"
    first = ["Таблица 5", header, "Болты крышки                     20-25", "", "Гайки шкива      40-50", "Болты фланца     10-12", "Винты кожуха     3-5"]
    second = [header, "Болты насоса                     8-10", "Гайки коллектора                 18-22", "Пробка слива                     25-30"]
    fake_pages(monkeypatch, [first, second])
    paragraphs = [fragment.text for fragment in extract_fragments(manual) if fragment.kind == "paragraph"]
    assert paragraphs == [" ".join(line.strip() for line in first[4:]), " ".join(line.strip() for line in second)]


def test_two_line_column_header_is_joined(manual, monkeypatch):
    table = [
        "Таблица 5",
        "Наименование соединения          Момент",
        "                              затяжки, Н·м",
        "Болты крышки                     20-25",
        "гайки шкива                      40-50",
    ]
    fake_pages(monkeypatch, [table])
    rows = extract_fragments(manual)
    assert [row.headers for row in rows] == [["Наименование соединения", "Момент затяжки, Н·м"]] * 2
    assert rows[0].search_text() == "Таблица 5. Наименование соединения: Болты крышки; Момент затяжки, Н·м: 20-25"


def test_hyphenated_word_is_found_and_fragment_text_stays_verbatim(manual, store, monkeypatch):
    fake_pages(
        monkeypatch,
        [["Тепловой зазор кла-", "панов проверяйте щупом на холодном двигателе."], ["Уровень масла проверяйте щупом."]],
    )
    store.import_document(META, manual)
    hits = search(store, "УЧ-ДВС-А", "зазор клапанов")
    assert hits[0].excerpt == "Тепловой зазор кла- панов проверяйте щупом на холодном двигателе."
    assert "клапан" in terms(hits[0].excerpt)


def test_hyphen_joining_keeps_ranges_and_designations():
    assert terms("зазор 0,25- 0,30 мм") == ["зазор", "n0d25", "n0d30", "zumm"]
    assert terms("болт М12- 6g, разрез А- А") == terms("болт М12 6g, разрез А А")
    assert terms("масло- и топливопроводы") == terms("масло и топливопроводы")
    assert terms("жидкостно-масляный") == ["жидкостн", "маслян"]
    # Вторая часть остаётся отдельным словом: после переноса может идти слово соседнего столбца.
    assert terms("подшип- замените") == ["подшипзамен", "замен"]


@pytest.mark.parametrize(
    ("document_id", "revision"),
    [("УЧ-1/УЧ-2 РЭ", "r1"), ("УЧ-1 РЭ", "r#1"), ("УЧ-1 РЭ?", "r1"), ("УЧ-1\nРЭ", "r1"), ("УЧ-1 РЭ", "")],
)
def test_identifiers_that_break_page_links_are_rejected(manual, store, document_id, revision):
    meta = DocumentMeta(document_id, revision, "Синтетика", ("УЧ-ДВС-А",), "approved")
    with pytest.raises(RegistryError, match="document_id|revision"):
        store.import_document(meta, manual)
    assert store.document(document_id, revision) is None


def test_demo_fragments_do_not_depend_on_pdftotext(store, tmp_path, monkeypatch):
    store.import_manifest(DEMO / "manifest.json")
    monkeypatch.setattr(extract.shutil, "which", lambda program: None)
    bare = KnowledgeStore(tmp_path / "bare.sqlite3")
    bare.initialize()
    bare.import_manifest(DEMO / "manifest.json")
    with store.connect() as first, bare.connect() as second:
        query = "SELECT evidence_id, search_text FROM fragments ORDER BY evidence_id"
        assert [tuple(row) for row in first.execute(query)] == [tuple(row) for row in second.execute(query)]


def test_demo_probe_ids_match_committed_run(store):
    store.import_manifest(DEMO / "manifest.json")
    committed = json.loads((DEMO / "b0-probe.json").read_text("utf-8"))["probes"]
    ranked = [[hit["evidence_id"] for hit in probe["ranked"]] for probe in b0_probe.run(store)]
    assert ranked == [[hit["evidence_id"] for hit in probe["ranked"]] for probe in committed]
