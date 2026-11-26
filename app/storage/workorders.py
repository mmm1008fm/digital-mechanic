import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from app.api.errors import stale_result
from app.diagnostics.models import DiagnosticResult
from app.diagnostics.presentation import session_state
from app.workorders.context import Actor
from app.workorders.draft import confirm_draft
from app.workorders.errors import already_confirmed, not_anomaly, stale_preview
from app.workorders.models import DefectRequest, Draft, Preview


class WorkorderStore:
    """Ревизии предпросмотра и подтверждённые заявки в той же базе SQLite, что и снимки диагностики."""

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
                CREATE TABLE IF NOT EXISTS defect_requests (
                    request_id TEXT PRIMARY KEY,
                    fleet_id TEXT NOT NULL,
                    result_id TEXT NOT NULL,
                    preview_revision INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    UNIQUE (fleet_id, result_id)
                );
                CREATE TRIGGER IF NOT EXISTS defect_requests_immutable
                    BEFORE UPDATE ON defect_requests
                    BEGIN SELECT RAISE(ABORT, 'Confirmed defect requests are immutable'); END;
                """
            )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute("BEGIN IMMEDIATE")
            yield database

    def save_preview(self, result_id: str, expected: int | None, comment: str | None, draft: Draft) -> Preview:
        with self.transaction() as database:
            if database.execute("SELECT 1 FROM defect_requests WHERE result_id = ?", (result_id,)).fetchone():
                raise already_confirmed()
            current = latest_revision(database, result_id)
            if current != expected:
                raise stale_preview()
            revision = (current or 0) + 1
            database.execute(
                "INSERT INTO defect_previews (result_id, revision, comment, draft) VALUES (?, ?, ?, ?)",
                (result_id, revision, comment, draft.model_dump_json()),
            )
        return Preview(result_id=result_id, preview_revision=revision, draft=draft)

    def confirm(
        self, actor: Actor, current: DiagnosticResult, result_id: str, revision: int
    ) -> tuple[DefectRequest, bool]:
        """Заявка по ревизии предпросмотра и признак того, что она создана этим вызовом."""
        with self.transaction() as database:
            row = database.execute(
                "SELECT payload FROM defect_requests WHERE fleet_id = ? AND result_id = ?",
                (actor.fleet_id, result_id),
            ).fetchone()
            if row is not None:
                existing = DefectRequest.model_validate_json(row[0])
                if (existing.vehicle_id, existing.session_id) != (current.vehicle_id, current.session_id):
                    raise stale_result()
                if existing.confirmation.preview_revision != revision:
                    raise already_confirmed()
                return existing, False
            if current.result_id != result_id:
                raise stale_result()
            if session_state(current) != "anomaly":
                raise not_anomaly()
            if latest_revision(database, result_id) != revision:
                raise stale_preview()
            draft = database.execute(
                "SELECT draft FROM defect_previews WHERE result_id = ? AND revision = ?", (result_id, revision)
            ).fetchone()[0]
            payload = confirm_draft(current, Draft.model_validate_json(draft), revision, actor)
            database.execute(
                """
                INSERT INTO defect_requests (request_id, fleet_id, result_id, preview_revision, payload)
                VALUES (?, ?, ?, ?, ?)
                """,
                (payload.request_id, actor.fleet_id, result_id, revision, payload.model_dump_json()),
            )
        return payload, True

    def get_request(self, actor: Actor, request_id: str) -> DefectRequest | None:
        with closing(sqlite3.connect(self.path)) as database:
            row = database.execute(
                "SELECT payload FROM defect_requests WHERE fleet_id = ? AND request_id = ?",
                (actor.fleet_id, request_id),
            ).fetchone()
        return None if row is None else DefectRequest.model_validate_json(row[0])


def latest_revision(database: sqlite3.Connection, result_id: str) -> int | None:
    return database.execute(
        "SELECT MAX(revision) FROM defect_previews WHERE result_id = ?", (result_id,)
    ).fetchone()[0]
