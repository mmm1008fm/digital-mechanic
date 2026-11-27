import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.api.errors import stale_result
from app.diagnostics.models import DiagnosticResult
from app.diagnostics.presentation import session_state
from app.workorders.context import Actor
from app.workorders.delivery import rule
from app.workorders.draft import confirm_draft
from app.workorders.errors import (
    already_confirmed,
    delivery_in_progress,
    duplicate_risk,
    not_anomaly,
    stale_preview,
)
from app.workorders.models import DefectRequest, Delivery, DeliveryStatus, Draft, Preview

# Дольше этого срока одна попытка передачи не длится: более старый `queued` остался от сбоя до отправки.
IN_FLIGHT = timedelta(seconds=60)
STORED = """
    SELECT r.payload, d.status, d.ticket_id, d.reason, d.attempt, d.updated_at
    FROM defect_requests r LEFT JOIN defect_deliveries d USING (request_id)
    WHERE r.fleet_id = ? AND r.{column} = ?
"""


class WorkorderStore:
    """Ревизии предпросмотра, подтверждённые заявки и исходы их передачи в той же базе SQLite, что и снимки."""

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
                CREATE TABLE IF NOT EXISTS defect_deliveries (
                    request_id TEXT PRIMARY KEY REFERENCES defect_requests (request_id),
                    status TEXT NOT NULL
                        CHECK (status IN ('local', 'queued', 'delivered', 'failed', 'pending_reconciliation')),
                    ticket_id TEXT,
                    reason TEXT,
                    attempt INTEGER NOT NULL,
                    updated_at TEXT NOT NULL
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

    def preview_state(self, actor: Actor, result_id: str) -> tuple[int | None, str | None]:
        """Последняя ревизия предпросмотра и номер подтверждённой заявки по снимку."""
        with closing(sqlite3.connect(self.path)) as database:
            request = database.execute(
                "SELECT request_id FROM defect_requests WHERE fleet_id = ? AND result_id = ?",
                (actor.fleet_id, result_id),
            ).fetchone()
            return latest_revision(database, result_id), request and request[0]

    def confirm(
        self, actor: Actor, current: DiagnosticResult, result_id: str, revision: int, transfer: bool
    ) -> tuple[DefectRequest, Delivery, bool]:
        """Заявка по ревизии предпросмотра, исход передачи и признак того, что заявка создана этим вызовом.

        При `transfer` вместе с заявкой фиксируется первая попытка передачи; отправляет её вызывающий.
        """
        with self.transaction() as database:
            found = stored(database, actor, "result_id", result_id)
            if found is not None:
                existing, delivery = found
                if (existing.vehicle_id, existing.session_id) != (current.vehicle_id, current.session_id):
                    raise stale_result()
                if existing.confirmation.preview_revision != revision:
                    raise already_confirmed()
                return existing, delivery, False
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
            delivery = Delivery(
                status="queued" if transfer else "local",
                attempt=int(transfer),
                updated_at=payload.confirmation.confirmed_at,
            )
            save_delivery(database, payload.request_id, delivery)
        return payload, delivery, True

    def get_request(self, actor: Actor, request_id: str) -> tuple[DefectRequest, Delivery] | None:
        with closing(sqlite3.connect(self.path)) as database:
            return stored(database, actor, "request_id", request_id)

    def find_request(self, actor: Actor, result_id: str) -> tuple[DefectRequest, Delivery] | None:
        """Подтверждённая заявка по снимку диагностики и исход её передачи."""
        with closing(sqlite3.connect(self.path)) as database:
            return stored(database, actor, "result_id", result_id)

    def vehicle_requests(self, actor: Actor, vehicle_id: str) -> list[DefectRequest]:
        """Подтверждённые заявки машины от ранней к поздней. До `initialize` заявок нет."""
        with closing(sqlite3.connect(self.path)) as database:
            try:
                rows = database.execute(
                    "SELECT payload FROM defect_requests WHERE fleet_id = ? ORDER BY rowid", (actor.fleet_id,)
                ).fetchall()
            except sqlite3.OperationalError:
                return []
        requests = [DefectRequest.model_validate_json(row[0]) for row in rows]
        return [request for request in requests if request.vehicle_id == vehicle_id]

    def claim_delivery(
        self, actor: Actor, request_id: str, confirm_duplicate_risk: bool
    ) -> tuple[DefectRequest, Delivery, bool] | None:
        """Занимает новую попытку передачи, если правила статуса её разрешают.

        Третий элемент говорит, что попытка занята и вызывающий должен отправить заявку.
        """
        with self.transaction() as database:
            found = stored(database, actor, "request_id", request_id)
            if found is None:
                return None
            payload, delivery = found
            retry = rule(delivery, toir_configured=True).retry
            if retry == "none":
                return payload, delivery, False
            if retry == "confirm_duplicate_risk" and not confirm_duplicate_risk:
                raise duplicate_risk()
            if delivery.status == "queued" and now() - delivery.updated_at < IN_FLIGHT:
                raise delivery_in_progress()
            delivery = Delivery(status="queued", attempt=delivery.attempt + 1, updated_at=now())
            save_delivery(database, request_id, delivery)
        return payload, delivery, True

    def record_delivery(
        self, request_id: str, attempt: int, status: DeliveryStatus, ticket_id: str | None, reason: str | None
    ) -> Delivery:
        """Записывает исход занятой попытки. Исход более старой попытки текущее состояние не меняет."""
        outcome = Delivery(
            status=status, ticket_id=ticket_id, reason=reason, attempt=attempt, updated_at=now()
        )
        with self.transaction() as database:
            database.execute(
                """
                UPDATE defect_deliveries
                SET status = :status, ticket_id = :ticket_id, reason = :reason, updated_at = :updated_at
                WHERE request_id = :request_id AND attempt = :attempt AND status = 'queued'
                """,
                {"request_id": request_id, **outcome.model_dump(mode="json")},
            )
            row = database.execute(
                "SELECT status, ticket_id, reason, attempt, updated_at FROM defect_deliveries WHERE request_id = ?",
                (request_id,),
            ).fetchone()
        return delivery_from(row)


def latest_revision(database: sqlite3.Connection, result_id: str) -> int | None:
    return database.execute(
        "SELECT MAX(revision) FROM defect_previews WHERE result_id = ?", (result_id,)
    ).fetchone()[0]


def now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def delivery_from(row: tuple) -> Delivery:
    status, ticket_id, reason, attempt, updated_at = row
    return Delivery(status=status, ticket_id=ticket_id, reason=reason, attempt=attempt, updated_at=updated_at)


def stored(
    database: sqlite3.Connection, actor: Actor, column: str, value: str
) -> tuple[DefectRequest, Delivery] | None:
    row = database.execute(STORED.format(column=column), (actor.fleet_id, value)).fetchone()
    if row is None:
        return None
    payload = DefectRequest.model_validate_json(row[0])
    if row[1] is None:  # заявка из базы до появления передачи
        return payload, Delivery(status="local", updated_at=payload.confirmation.confirmed_at)
    return payload, delivery_from(row[1:])


def save_delivery(database: sqlite3.Connection, request_id: str, delivery: Delivery) -> None:
    database.execute(
        """
        INSERT INTO defect_deliveries (request_id, status, ticket_id, reason, attempt, updated_at)
        VALUES (:request_id, :status, :ticket_id, :reason, :attempt, :updated_at)
        ON CONFLICT (request_id) DO UPDATE SET
            status = :status, ticket_id = :ticket_id, reason = :reason, attempt = :attempt, updated_at = :updated_at
        """,
        {"request_id": request_id, **delivery.model_dump(mode="json")},
    )
