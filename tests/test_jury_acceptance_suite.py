"""Приёмочный набор тестов жюри: запускает верификатор `scripts/verify_submission.py`
в pytest с подменным транспортом Mock ТОиР и проверяет 100% PASS без сети."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
import httpx2
import pytest

from app.knowledge.registry import KnowledgeStore
from app.main import DEMO_CARDS, DEMO_MANIFEST, create_app
from scripts.verify_submission import (
    AcceptanceAdapter,
    MockToirTransport,
    acceptance_cards,
    embedded_environment,
    format_table,
    main,
    run_verification,
)
from app.diagnostics.assessment import manual_assessor

EXPECTED_IDS = [
    "F1",
    "F2",
    "F3",
    "F4",
    "F5",
    "F6",
    "F7",
    "C1",
    "C2",
    "C3",
    "B1",
    "B2",
    "B3",
    "418",
    "ANTI-INJECTION",
]


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in (
        "MOCK_ML_URL",
        "MOCK_TOIR_URL",
        "NEURODVS_VEHICLES_PATH",
        "DIGITAL_MECHANIC_LLM_BASE_URL",
        "DIGITAL_MECHANIC_LLM_API_KEY",
        "DIGITAL_MECHANIC_LLM_MODEL",
    ):
        monkeypatch.delenv(variable, raising=False)


def test_jury_acceptance_suite_passes_100_percent_without_network(tmp_path) -> None:
    knowledge = KnowledgeStore(tmp_path / "knowledge.sqlite3")
    knowledge.initialize()
    knowledge.import_manifest(DEMO_MANIFEST)

    adapter = AcceptanceAdapter()
    toir_transport = MockToirTransport(adapter.valid_session_index())
    assessor = manual_assessor(knowledge, cards=acceptance_cards())
    app = create_app(
        adapter=adapter,
        db_path=tmp_path / "digital-mechanic.sqlite3",
        assessor=assessor,
        knowledge=knowledge,
        toir=toir_transport.client(),
        cards_path=DEMO_CARDS,
        llm=None,
    )

    with TestClient(app) as client:
        report = run_verification(client, toir_transport=toir_transport, strict=True, mode="pytest")

    assert report.ok, format_table(report)
    assert report.passed_count == report.total_count == len(EXPECTED_IDS)
    assert [item.id for item in report.checks] == EXPECTED_IDS
    assert all(item.status == "PASS" and item.detail for item in report.checks)

    # В ТОиР должна уйти ровно одна подтверждённая заявка с применимой процедурой (сеанс F7/С1).
    assert len(toir_transport.sent) == 1
    [ticket] = toir_transport.sent
    assert ticket["vehicle_id"] == "demo-vehicle-01"
    assert ticket["session_id"] == "demo-session-002"
    assert ticket["anomaly_type"] == "F01"
    assert ticket["urgency"] == "high"
    assert ticket["operations"]
    assert ticket["references"] and all(ref["pdf_page"] >= 1 for ref in ticket["references"])
    assert MockToirTransport.find_legacy_fields(ticket) == []


def test_cli_table_and_json_modes(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["--strict"])
    captured = capsys.readouterr().out
    assert exit_code == 0
    assert "ID" in captured and "Проверка" in captured and "Статус (PASS/FAIL)" in captured and "Детали" in captured
    assert "Итог приёмки: PASS (15/15 проверок пройдено" in captured
    for check_id in EXPECTED_IDS:
        assert check_id in captured

    json_exit = main(["--json", "--strict"])
    json_out = capsys.readouterr().out
    assert json_exit == 0
    payload = json.loads(json_out)
    assert payload["ok"] is True
    assert payload["passed"] == payload["total"] == len(EXPECTED_IDS)
    assert [item["id"] for item in payload["checks"]] == EXPECTED_IDS
    assert all(item["status"] == "PASS" and item["passed"] is True for item in payload["checks"])


def test_verifier_detects_failure_and_returns_non_zero() -> None:
    with embedded_environment() as (client, toir_transport):
        toir_transport.forced_status = 503
        report = run_verification(client, toir_transport=toir_transport, strict=True, mode="negative")
    assert not report.ok
    checks = {item.id: item for item in report.checks}
    assert checks["F7"].status == "FAIL"
    assert "Итог приёмки: FAIL" in format_table(report)
