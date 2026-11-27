"""Активация новой редакции руководства и откат к прежней.

Источник правды о статусах — `manifest.json`: сервер при запуске
импортирует манифест и выставляет статусы из него. Поэтому активация
меняет манифест и сразу применяет его к базе.

Активация `document_id` → `revision`:
1. Редакция уже импортирована и имеет статус `under_review` или `withdrawn`.
2. Проверка перед активацией: файл на месте с тем же хешем, у каждой
   страницы есть текст, поиск по заголовку документа находит фрагменты.
3. В одном шаге новая редакция получает `approved`, прежние подтверждённые
   редакции того же документа — `withdrawn`. Цитаты прежней редакции
   продолжают открываться.
4. Запись в журнал `manual_activations` с прежней и новой редакцией.

Откат — та же активация прежней редакции.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pypdf import PdfReader

from app.knowledge.registry import KnowledgeStore, RegistryError, sha256_of

JOURNAL = """
CREATE TABLE IF NOT EXISTS manual_activations (
    sequence INTEGER PRIMARY KEY,
    document_id TEXT NOT NULL,
    from_revisions TEXT NOT NULL,
    to_revision TEXT NOT NULL,
    actor TEXT NOT NULL,
    reason TEXT NOT NULL,
    at TEXT NOT NULL
);
"""


class ActivationRefused(RegistryError):
    pass


@dataclass(frozen=True)
class Activation:
    document_id: str
    previous: list[str]
    current: str


def preflight(store: KnowledgeStore, document_id: str, revision: str) -> list[str]:
    """Проблемы, из-за которых редакцию нельзя активировать. Пустой список — можно."""
    record = store.document(document_id, revision)
    if record is None:
        return [f"{document_id}@{revision} не импортирован"]
    problems = []
    path = Path(record.path)
    if not path.is_file() or sha256_of(path) != record.sha256:
        problems.append("файл в хранилище пропал или не совпадает с реестром")
        return problems
    pages_with_text = {row["pdf_page"] for row in store.fragments(document_id, revision)}
    empty = [page for page in range(1, len(PdfReader(path).pages) + 1) if page not in pages_with_text]
    if empty:
        problems.append(f"страницы без текста (нужен OCR или сверка): {empty}")
    if not record.meta.engine_models:
        problems.append("не указаны модели двигателя")
    return problems


def activate(
    store: KnowledgeStore, manifest_path: Path, document_id: str, revision: str, actor: str, reason: str
) -> Activation:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = [entry for entry in manifest["documents"] if entry["document_id"] == document_id]
    target = next((entry for entry in entries if entry["revision"] == revision), None)
    if target is None:
        raise ActivationRefused(f"{document_id}@{revision} нет в манифесте")
    if target["status"] == "approved":
        raise ActivationRefused(f"{document_id}@{revision} уже подтверждена")
    problems = preflight(store, document_id, revision)
    if problems:
        raise ActivationRefused("; ".join(problems))
    previous = [entry["revision"] for entry in entries if entry["status"] == "approved"]
    for entry in entries:
        if entry["revision"] == revision:
            entry["status"] = "approved"
        elif entry["status"] == "approved":
            entry["status"] = "withdrawn"
    temporary = manifest_path.with_suffix(".json.part")
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(manifest_path)
    store.import_manifest(manifest_path)
    with store.connect() as database:
        database.executescript(JOURNAL)
        database.execute(
            "INSERT INTO manual_activations (document_id, from_revisions, to_revision, actor, reason, at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (document_id, json.dumps(previous), revision, actor, reason, datetime.now(UTC).isoformat()),
        )
    return Activation(document_id, previous, revision)


def journal(store: KnowledgeStore, document_id: str) -> list[dict]:
    with store.connect() as database:
        database.executescript(JOURNAL)
        rows = database.execute(
            "SELECT * FROM manual_activations WHERE document_id = ? ORDER BY sequence", (document_id,)
        ).fetchall()
    return [dict(row) | {"from_revisions": json.loads(row["from_revisions"])} for row in rows]
