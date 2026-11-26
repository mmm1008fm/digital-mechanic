import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from app.workorders.errors import stale_preview
from app.workorders.models import Draft, Preview


class WorkorderStore:
    """Ревизии предпросмотра дефектовки в той же базе SQLite, что и снимки диагностики."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as database:
            database.executescript(
                """
                CREATE TABLE IF NOT EXISTS defect_previews (
                    result_id TEXT NOT NULL,
                    revision INTEGER NOT NULL CHECK (revision >= 1),
                    comment TEXT,
                    draft TEXT NOT NULL,
                    PRIMARY KEY (result_id, revision)
                );
                """
            )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute("BEGIN IMMEDIATE")
            yield database

    def save_preview(self, result_id: str, expected: int | None, comment: str | None, draft: Draft) -> Preview:
        with self.transaction() as database:
            current = database.execute(
                "SELECT MAX(revision) FROM defect_previews WHERE result_id = ?", (result_id,)
            ).fetchone()[0]
            if current != expected:
                raise stale_preview()
            revision = (current or 0) + 1
            database.execute(
                "INSERT INTO defect_previews (result_id, revision, comment, draft) VALUES (?, ?, ?, ?)",
                (result_id, revision, comment, draft.model_dump_json()),
            )
        return Preview(result_id=result_id, preview_revision=revision, draft=draft)
