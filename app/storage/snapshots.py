import sqlite3
from contextlib import closing
from pathlib import Path

from app.diagnostics.adapter import InvalidDiagnosticResult
from app.diagnostics.models import DiagnosticResult


class SnapshotStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as database:
            database.executescript(
                """
                CREATE TABLE IF NOT EXISTS diagnostic_snapshots (
                    sequence INTEGER PRIMARY KEY,
                    result_id TEXT NOT NULL UNIQUE,
                    vehicle_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS diagnostic_snapshots_session
                    ON diagnostic_snapshots (vehicle_id, session_id, sequence DESC);
                """
            )

    def remember(self, result: DiagnosticResult) -> DiagnosticResult:
        with closing(sqlite3.connect(self.path)) as database, database:
            database.execute("BEGIN IMMEDIATE")
            previous = database.execute(
                "SELECT payload FROM diagnostic_snapshots WHERE result_id = ?", (result.result_id,)
            ).fetchone()
            if previous is None:
                database.execute(
                    """
                    INSERT INTO diagnostic_snapshots (result_id, vehicle_id, session_id, payload)
                    VALUES (?, ?, ?, ?)
                    """,
                    (result.result_id, result.vehicle_id, result.session_id, result.model_dump_json()),
                )
                return result
            if DiagnosticResult.model_validate_json(previous[0]) != result:
                raise InvalidDiagnosticResult("Result ID refers to a different snapshot")
            current = database.execute(
                """
                SELECT payload FROM diagnostic_snapshots
                WHERE vehicle_id = ? AND session_id = ?
                ORDER BY sequence DESC LIMIT 1
                """,
                (result.vehicle_id, result.session_id),
            ).fetchone()
            return DiagnosticResult.model_validate_json(current[0])

    def get(self, result_id: str) -> DiagnosticResult | None:
        with closing(sqlite3.connect(self.path)) as database:
            row = database.execute(
                "SELECT payload FROM diagnostic_snapshots WHERE result_id = ?", (result_id,)
            ).fetchone()
        return None if row is None else DiagnosticResult.model_validate_json(row[0])
