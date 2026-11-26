"""Реестр редакций руководств и их фрагментов в SQLite.

Документ в одной редакции имеет `document_id`, `revision`, SHA-256 файла,
точные ключи моделей двигателя и статус. Повторный импорт того же файла
ничего не дублирует. Другой файл под той же редакцией — ошибка: новая
редакция должна получить новый `revision`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from app.knowledge.evidence import _canonical, citation, stable_evidence_id
from app.knowledge.extract import EXTRACTORS, PART_CODE, Extraction, Fragment, extract_document
from app.knowledge.text import terms

STATUSES = {"approved", "under_review", "withdrawn"}
# document_id и revision входят в путь маршрута PDF и в evidence_id.
FORBIDDEN_IN_ID = re.compile(r"[/#?\x00-\x1f\x7f]")
# Версия схемы и правил evidence_id. При росте локальная база пересобирается импортом.
SCHEMA_VERSION = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    document_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    sha256 TEXT NOT NULL UNIQUE,
    path TEXT NOT NULL,
    page_count INTEGER NOT NULL,
    PRIMARY KEY (document_id, revision)
);
CREATE TABLE IF NOT EXISTS document_models (
    document_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    engine_model TEXT NOT NULL,
    PRIMARY KEY (document_id, revision, engine_model),
    FOREIGN KEY (document_id, revision) REFERENCES documents (document_id, revision) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS document_models_model ON document_models (engine_model);
CREATE TABLE IF NOT EXISTS fragments (
    evidence_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL,
    revision TEXT NOT NULL,
    pdf_page INTEGER NOT NULL,
    printed_page TEXT,
    ordinal INTEGER NOT NULL,
    kind TEXT NOT NULL,
    section TEXT,
    table_caption TEXT,
    headers TEXT NOT NULL,
    cells TEXT NOT NULL,
    continued_from_page INTEGER,
    text TEXT NOT NULL,
    search_text TEXT NOT NULL,
    codes TEXT NOT NULL,
    source TEXT NOT NULL,
    review_flags TEXT NOT NULL,
    verified INTEGER NOT NULL,
    verified_by TEXT,
    FOREIGN KEY (document_id, revision) REFERENCES documents (document_id, revision) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS fragments_document ON fragments (document_id, revision, pdf_page, ordinal);
CREATE VIRTUAL TABLE IF NOT EXISTS fragment_index USING fts5(
    evidence_id UNINDEXED,
    terms,
    codes,
    tokenize = "unicode61 remove_diacritics 0"
);
"""


def code_term(code: str) -> str:
    """Код детали одним токеном FTS5: 4090.1003020 -> c4090x1003020."""
    return "c" + code.replace(".", "x").replace("-", "y")


def index_terms(row: sqlite3.Row) -> tuple[str, str]:
    context = " ".join(part for part in (row["section"], row["search_text"]) if part)
    return " ".join(terms(context)), " ".join(code_term(code) for code in json.loads(row["codes"]))


class RegistryError(Exception):
    pass


class RevisionConflict(RegistryError):
    """Под той же редакцией уже зарегистрирован другой файл."""


class DuplicateFile(RegistryError):
    """Тот же файл уже зарегистрирован под другим документом или редакцией."""


@dataclass(frozen=True)
class DocumentMeta:
    document_id: str
    revision: str
    title: str
    engine_models: tuple[str, ...]
    status: str

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise RegistryError(f"Неизвестный статус {self.status!r}")
        if not self.engine_models:
            raise RegistryError("Нужна хотя бы одна точная модель двигателя")


@dataclass(frozen=True)
class DocumentRecord:
    meta: DocumentMeta
    sha256: str
    path: str
    page_count: int


@dataclass(frozen=True)
class ImportResult:
    document_id: str
    revision: str
    outcome: str  # imported | unchanged
    fragments: int
    pages: int = 0
    empty_pages: int = 0  # страниц, с которых в базу не попал ни один фрагмент
    fallback_pages: int = 0  # страниц, прочитанных запасным извлекателем при этом импорте


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def evidence_ids_for(meta: DocumentMeta, fragments: list[Fragment]) -> list[str]:
    seen: dict[tuple[int, str, str], int] = {}
    result = []
    for fragment in fragments:
        content = fragment.search_text()
        # Счётчик повторов считает тот же канонический текст, что и хеш: иначе «болт  крышки»
        # и «болт крышки» на одной странице получили бы один идентификатор.
        key = (fragment.pdf_page, fragment.kind, _canonical(content))
        seen[key] = seen.get(key, 0) + 1
        result.append(
            stable_evidence_id(meta.document_id, meta.revision, fragment.pdf_page, fragment.kind, content, seen[key])
        )
    return result


class KnowledgeStore:
    """`files_dir` хранит копии оригиналов по хешу: `<sha256>.pdf`.

    Сервер отдаёт только копию, поэтому замена или удаление исходного файла
    после импорта не меняет то, что открывает прежняя цитата.
    """

    def __init__(self, path: Path, files_dir: Path | None = None) -> None:
        self.path = path
        self.files_dir = files_dir if files_dir is not None else path.parent / "manuals"

    def _store_original(self, pdf_path: Path, digest: str) -> Path:
        self.files_dir.mkdir(parents=True, exist_ok=True)
        target = self.files_dir / f"{digest}.pdf"
        if not target.exists() or sha256_of(target) != digest:
            temporary = target.with_suffix(".pdf.part")
            shutil.copyfile(pdf_path, temporary)
            if sha256_of(temporary) != digest:
                temporary.unlink()
                raise RegistryError("Файл изменился во время импорта")
            os.replace(temporary, target)
        return target

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as database:
            database.row_factory = sqlite3.Row
            database.execute("PRAGMA foreign_keys = ON")
            with database:
                yield database

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as database:
            version = database.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                self._backup_before_reset(database, version)
                database.executescript(
                    "DROP TABLE IF EXISTS fragment_index; DROP TABLE IF EXISTS fragments;"
                    "DROP TABLE IF EXISTS document_models; DROP TABLE IF EXISTS documents;"
                )
            database.executescript(SCHEMA)
            database.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _backup_before_reset(self, database: sqlite3.Connection, version: int) -> None:
        """Пересоздание схемы стирает сверки моториста, поэтому прежняя база сохраняется рядом."""
        tables = {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "documents" not in tables or not database.execute("SELECT COUNT(*) FROM documents").fetchone()[0]:
            return
        backup = self.path.with_name(f"{self.path.name}.schema-{version}.bak")
        shutil.copyfile(self.path, backup)
        print(
            f"Схема базы руководств изменилась ({version} → {SCHEMA_VERSION}): база пересоздана, "
            f"прежняя сохранена в {backup}. Повторите импорт и сверки.",
            file=sys.stderr,
        )

    def import_document(
        self, meta: DocumentMeta, pdf_path: Path, ocr_path: Path | None = None, extractor: str = "pypdf"
    ) -> ImportResult:
        for name, value in (("document_id", meta.document_id), ("revision", meta.revision)):
            if not value or FORBIDDEN_IN_ID.search(value):
                raise RegistryError(
                    f"{name} {value!r}: нужна непустая строка без «/», «#», «?» и управляющих символов, "
                    "иначе PDF не открыть по ссылке"
                )
        if extractor not in EXTRACTORS:
            raise RegistryError(f"Неизвестный извлекатель {extractor!r}, допустимы: {', '.join(EXTRACTORS)}")
        digest = sha256_of(pdf_path)
        with self.connect() as database:
            database.execute("BEGIN IMMEDIATE")
            existing = database.execute(
                "SELECT sha256, page_count FROM documents WHERE document_id = ? AND revision = ?",
                (meta.document_id, meta.revision),
            ).fetchone()
            if existing is not None:
                if existing["sha256"] != digest:
                    raise RevisionConflict(
                        f"{meta.document_id}@{meta.revision} уже зарегистрирован с другим файлом"
                    )
                self._update_meta(database, meta)
                # Пропавшая или испорченная копия оригинала восстанавливается из того же файла.
                stored = self._store_original(pdf_path, digest)
                count, filled = database.execute(
                    "SELECT COUNT(*), COUNT(DISTINCT pdf_page) FROM fragments WHERE document_id = ? AND revision = ?",
                    (meta.document_id, meta.revision),
                ).fetchone()
                pages = existing["page_count"]
                if count == 0:
                    # Скан был импортирован без файла OCR: теперь текст появился.
                    extraction = extract_document(stored, extractor, ocr_path)
                    if extraction.fragments:
                        self._insert_fragments(database, meta, extraction.fragments)
                        self._index(database, meta.document_id, meta.revision)
                        return self._imported(meta, extraction)
                return ImportResult(meta.document_id, meta.revision, "unchanged", count, pages, pages - filled)
            owner = database.execute(
                "SELECT document_id, revision FROM documents WHERE sha256 = ?", (digest,)
            ).fetchone()
            if owner is not None:
                raise DuplicateFile(
                    f"Файл уже зарегистрирован как {owner['document_id']}@{owner['revision']}"
                )
            stored = self._store_original(pdf_path, digest)
            extraction = extract_document(stored, extractor, ocr_path)
            database.execute(
                "INSERT INTO documents VALUES (?, ?, ?, ?, ?, ?, ?)",
                (meta.document_id, meta.revision, meta.title, meta.status, digest, str(stored), extraction.page_count),
            )
            self._update_meta(database, meta)
            self._insert_fragments(database, meta, extraction.fragments)
            self._index(database, meta.document_id, meta.revision)
            return self._imported(meta, extraction)

    @staticmethod
    def _imported(meta: DocumentMeta, extraction: Extraction) -> ImportResult:
        return ImportResult(
            meta.document_id,
            meta.revision,
            "imported",
            len(extraction.fragments),
            extraction.page_count,
            len(extraction.empty_pages),
            len(extraction.fallback_pages),
        )

    @staticmethod
    def _insert_fragments(database: sqlite3.Connection, meta: DocumentMeta, fragments: list[Fragment]) -> None:
        database.executemany(
            "INSERT INTO fragments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    evidence_id,
                    meta.document_id,
                    meta.revision,
                    fragment.pdf_page,
                    fragment.printed_page,
                    fragment.ordinal,
                    fragment.kind,
                    fragment.section,
                    fragment.table_caption,
                    json.dumps(fragment.headers, ensure_ascii=False),
                    json.dumps(fragment.cells, ensure_ascii=False),
                    fragment.continued_from_page,
                    fragment.text,
                    fragment.search_text(),
                    json.dumps(fragment.codes),
                    fragment.source,
                    json.dumps(fragment.flags, ensure_ascii=False),
                    # Текст из OCR не выдаётся, пока его не сверил человек, даже при высокой уверенности.
                    0 if fragment.source == "ocr" and fragment.kind != "heading" else 1,
                    None,
                )
                for evidence_id, fragment in zip(evidence_ids_for(meta, fragments), fragments, strict=True)
            ],
        )

    @staticmethod
    def _index(database: sqlite3.Connection, document_id: str, revision: str) -> None:
        rows = database.execute(
            "SELECT * FROM fragments WHERE document_id = ? AND revision = ?", (document_id, revision)
        ).fetchall()
        database.executemany(
            "DELETE FROM fragment_index WHERE evidence_id = ?", [(row["evidence_id"],) for row in rows]
        )
        database.executemany(
            "INSERT INTO fragment_index (evidence_id, terms, codes) VALUES (?, ?, ?)",
            [(row["evidence_id"], *index_terms(row)) for row in rows],
        )

    def reindex(self) -> int:
        """Перестроить поисковый индекс после смены нормализации текста."""
        with self.connect() as database:
            database.execute("DELETE FROM fragment_index")
            documents = database.execute("SELECT document_id, revision FROM documents").fetchall()
            for document in documents:
                self._index(database, document["document_id"], document["revision"])
            return database.execute("SELECT COUNT(*) FROM fragment_index").fetchone()[0]

    @staticmethod
    def _update_meta(database: sqlite3.Connection, meta: DocumentMeta) -> None:
        """Статус и применимость может менять моторист без замены файла."""
        database.execute(
            "UPDATE documents SET title = ?, status = ? WHERE document_id = ? AND revision = ?",
            (meta.title, meta.status, meta.document_id, meta.revision),
        )
        database.execute(
            "DELETE FROM document_models WHERE document_id = ? AND revision = ?",
            (meta.document_id, meta.revision),
        )
        database.executemany(
            "INSERT INTO document_models VALUES (?, ?, ?)",
            [(meta.document_id, meta.revision, model) for model in meta.engine_models],
        )

    def import_manifest(self, manifest_path: Path) -> list[ImportResult]:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        results = []
        for entry in manifest["documents"]:
            meta = DocumentMeta(
                document_id=entry["document_id"],
                revision=entry["revision"],
                title=entry["title"],
                engine_models=tuple(entry["engine_models"]),
                status=entry["status"],
            )
            pdf = (manifest_path.parent / entry["file"]).resolve()
            ocr = None
            if entry.get("ocr"):
                # Файл OCR лежит рядом с манифестом или рядом с самим PDF.
                ocr = (manifest_path.parent / entry["ocr"]).resolve()
                if not ocr.exists():
                    ocr = (pdf.parent / entry["ocr"]).resolve()
            results.append(self.import_document(meta, pdf, ocr, entry.get("extractor", "pypdf")))
        return results

    def document(self, document_id: str, revision: str) -> DocumentRecord | None:
        with self.connect() as database:
            row = database.execute(
                "SELECT * FROM documents WHERE document_id = ? AND revision = ?", (document_id, revision)
            ).fetchone()
            if row is None:
                return None
            models = tuple(
                model
                for (model,) in database.execute(
                    "SELECT engine_model FROM document_models WHERE document_id = ? AND revision = ? "
                    "ORDER BY engine_model",
                    (document_id, revision),
                )
            )
        meta = DocumentMeta(row["document_id"], row["revision"], row["title"], models, row["status"])
        return DocumentRecord(meta, row["sha256"], row["path"], row["page_count"])

    def fragments(self, document_id: str, revision: str) -> list[sqlite3.Row]:
        with self.connect() as database:
            return database.execute(
                "SELECT * FROM fragments WHERE document_id = ? AND revision = ? ORDER BY pdf_page, ordinal",
                (document_id, revision),
            ).fetchall()

    def evidence(self, evidence_ids: list[str]) -> dict[str, sqlite3.Row]:
        if not evidence_ids:
            return {}
        with self.connect() as database:
            rows = database.execute(
                f"SELECT * FROM fragments WHERE evidence_id IN ({','.join('?' * len(evidence_ids))})",
                evidence_ids,
            ).fetchall()
        return {row["evidence_id"]: row for row in rows}

    def citations(self, evidence_ids: list[str]) -> list[dict]:
        """Цитаты в порядке запроса. Неизвестный идентификатор — ошибка, а не пропуск."""
        rows = self.evidence(evidence_ids)
        unknown = [evidence_id for evidence_id in evidence_ids if evidence_id not in rows]
        if unknown:
            raise RegistryError(f"Неизвестные evidence_id: {', '.join(unknown)}")
        return [citation(rows[evidence_id]) for evidence_id in evidence_ids]

    def review_queue(self) -> list[sqlite3.Row]:
        """Фрагменты, которые нельзя выдавать до сверки по оригиналу."""
        with self.connect() as database:
            return database.execute(
                "SELECT * FROM fragments WHERE verified = 0 ORDER BY document_id, revision, pdf_page, ordinal"
            ).fetchall()

    def verify(self, evidence_id: str, actor: str, corrected: list[str] | str | None = None) -> None:
        """Моторист сверил фрагмент с оригиналом. `corrected` — исправленные ячейки или текст.

        `evidence_id` не меняется: он описывает место в документе, а исправленный
        текст становится тем, что видит поиск и цитата.
        """
        with self.connect() as database:
            row = database.execute("SELECT * FROM fragments WHERE evidence_id = ?", (evidence_id,)).fetchone()
            if row is None:
                raise RegistryError(f"Неизвестный evidence_id {evidence_id}")
            text, cells, search_text = row["text"], json.loads(row["cells"]), row["search_text"]
            if corrected is not None:
                if row["kind"] == "table_row":
                    if not isinstance(corrected, list) or len(corrected) != len(cells):
                        raise RegistryError("Для строки таблицы передайте все ячейки")
                    cells, text = corrected, " ".join(corrected)
                    pairs = "; ".join(
                        f"{head}: {cell}"
                        for head, cell in zip(json.loads(row["headers"]), cells, strict=False)
                        if cell
                    )
                    search_text = f"{row['table_caption']}. {pairs}"
                else:
                    text = search_text = corrected if isinstance(corrected, str) else " ".join(corrected)
            database.execute(
                "UPDATE fragments SET text = ?, cells = ?, search_text = ?, codes = ?, verified = 1, verified_by = ? "
                "WHERE evidence_id = ?",
                (text, json.dumps(cells, ensure_ascii=False), search_text,
                 json.dumps(sorted(set(PART_CODE.findall(text)))), actor, evidence_id),
            )
            self._index(database, row["document_id"], row["revision"])
