from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from app.knowledge.registry import KnowledgeStore
from quality.measure_customer import (
    CONTROL_QUESTIONS,
    QuestionCase,
    format_markdown,
    main,
    percentile,
    run_benchmark,
)

ROOT = Path(__file__).resolve().parents[1]
DEMO_MANIFEST = ROOT / "app" / "knowledge" / "demo" / "manifest.json"


@pytest.fixture(scope="module")
def base_demo_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    db_path = tmp_path_factory.mktemp("demo_customer_eval") / "knowledge.sqlite3"
    store = KnowledgeStore(db_path)
    store.initialize()
    store.import_manifest(DEMO_MANIFEST)
    # Дополняем учебный фрагмент п. 2.3 ключевой фразой карточки F01 через штатную сверку моториста,
    # чтобы на синтетическом корпусе проверить и прохождение ticket_request(...) для кода F01..F14.
    fragments = store.fragments("demo-manual-a", "demo-1")
    check_fragment = next(
        row for row in fragments if row["pdf_page"] == 4 and row["text"].startswith("2.3.")
    )
    store.verify(
        check_fragment["evidence_id"],
        actor="demo-mechanic",
        corrected=(
            f"{check_fragment['text']} "
            "Проверить или отрегулировать зазор в приводе клапанов регулировочным винтом."
        ),
    )
    return db_path


@pytest.fixture
def demo_db(base_demo_db: Path, tmp_path: Path) -> Path:
    target = tmp_path / "knowledge.sqlite3"
    shutil.copy(base_demo_db, target)
    return target


@pytest.fixture
def vehicles_path(tmp_path: Path) -> Path:
    payload = {
        "schema_version": 1,
        "synthetic": True,
        "model_version": "demo-v1",
        "vehicles": [
            {
                "vehicle_id": "DEMO-V1",
                "garage_no": "Г-01",
                "make": "Учебная",
                "model": "УЧ-1",
                "vehicle_type": "грузовой автомобиль",
                "engine_model": "УЧ-ДВС-А",
                "fuel": "дизель",
                "sessions": [
                    {
                        "session_id": "S-001",
                        "checked_at": "2026-11-01T10:00:00+03:00",
                        "vehicle_id": "DEMO-V1",
                        "status": "normal",
                        "anomaly_type": None,
                        "anomaly_title": None,
                        "anomaly_score": 0.08,
                        "confidence": 0.9,
                        "signal_quality": "good",
                        "description": "Норма",
                        "model_version": "demo-v1",
                    },
                    {
                        "session_id": "S-002",
                        "checked_at": "2026-11-02T10:00:00+03:00",
                        "vehicle_id": "DEMO-V1",
                        "status": "anomaly",
                        "anomaly_type": "F01",
                        "anomaly_title": "Клапанный механизм",
                        "anomaly_score": 0.84,
                        "confidence": 0.88,
                        "signal_quality": "good",
                        "description": "Цокот клапанов",
                        "model_version": "demo-v1",
                    },
                    # Повторная сессия с той же парой (УЧ-ДВС-А, F01) должна дедуплицироваться.
                    {
                        "session_id": "S-003",
                        "checked_at": "2026-11-03T10:00:00+03:00",
                        "vehicle_id": "DEMO-V1",
                        "status": "anomaly",
                        "anomaly_type": "F01",
                        "anomaly_title": "Клапанный механизм",
                        "anomaly_score": 0.89,
                        "confidence": 0.91,
                        "signal_quality": "good",
                        "description": "Повторный цокот клапанов",
                        "model_version": "demo-v1",
                    },
                    {
                        "session_id": "S-004",
                        "checked_at": "2026-11-04T10:00:00+03:00",
                        "vehicle_id": "DEMO-V1",
                        "status": "anomaly",
                        "anomaly_type": "DEMO_UNCLASSIFIED_SOUND",
                        "anomaly_title": "Учебный звуковой признак",
                        "anomaly_score": 0.75,
                        "confidence": 0.8,
                        "signal_quality": "good",
                        "description": "Повторяющийся стук",
                        "model_version": "demo-v1",
                    },
                    {
                        "session_id": "S-005",
                        "checked_at": "2026-11-05T10:00:00+03:00",
                        "vehicle_id": "DEMO-V1",
                        "status": "anomaly",
                        "anomaly_type": "F02",
                        "anomaly_title": "Низкое давление масла",
                        "anomaly_score": 0.81,
                        "confidence": 0.77,
                        "signal_quality": "good",
                        "description": "Падение давления масла",
                        "model_version": "demo-v1",
                    },
                    {
                        "session_id": "S-006",
                        "checked_at": "2026-11-06T10:00:00+03:00",
                        "vehicle_id": "DEMO-V1",
                        "status": "anomaly",
                        "anomaly_type": "F09",
                        "anomaly_title": "Турбокомпрессор, наддув",
                        "anomaly_score": 0.72,
                        "confidence": 0.7,
                        "signal_quality": "good",
                        "description": "Свист турбины",
                        "model_version": "demo-v1",
                    },
                    {
                        "session_id": "S-007",
                        "checked_at": "2026-11-07T10:00:00+03:00",
                        "vehicle_id": "DEMO-V1",
                        "status": "check_failed",
                        "anomaly_type": None,
                        "anomaly_title": None,
                        "anomaly_score": None,
                        "confidence": None,
                        "signal_quality": "bad",
                        "description": "Шум микрофона",
                        "model_version": "demo-v1",
                    },
                ],
            },
            {
                "vehicle_id": "DEMO-V2",
                "garage_no": "Г-02",
                "make": "Учебная",
                "model": "УЧ-2",
                "vehicle_type": "автобус",
                "engine_model": "УЧ-ДВС-В",
                "fuel": "бензин",
                "sessions": [
                    {
                        "session_id": "S-008",
                        "checked_at": "2026-11-08T10:00:00+03:00",
                        "vehicle_id": "DEMO-V2",
                        "status": "anomaly",
                        "anomaly_type": "F01",
                        "anomaly_title": "Клапанный механизм",
                        "anomaly_score": 0.79,
                        "confidence": 0.83,
                        "signal_quality": "good",
                        "description": "Цокот на модели без руководств",
                        "model_version": "demo-v1",
                    }
                ],
            },
        ],
    }
    path = tmp_path / "vehicles.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_cli_exit_code_zero_and_markdown_json_outputs(
    demo_db: Path, vehicles_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out_md = tmp_path / "reports" / "customer-benchmark.md"
    out_json = tmp_path / "reports" / "customer-benchmark.json"

    exit_code = main(
        [
            "--db",
            str(demo_db),
            "--vehicles",
            str(vehicles_path),
            "--out-md",
            str(out_md),
            "--out-json",
            str(out_json),
        ]
    )
    assert exit_code == 0

    captured = capsys.readouterr()
    assert out_md.is_file()
    assert out_json.is_file()
    markdown = out_md.read_text(encoding="utf-8")
    assert captured.out == markdown

    assert "# Бенчмарк качества на корпусе руководств и парке ТС заказчика" in markdown
    assert "Нашли применимую процедуру с цитатами" in markdown
    assert "Ушли в отказ / ручную дефектовку" in markdown
    assert "Проходят `ticket_request(...)` для Mock ТОиР" in markdown
    assert "Таблица вопросов `PASS` / `ABSTAIN` / `MISS`" in markdown
    assert "demo-manual-a" in markdown

    report = json.loads(out_json.read_text(encoding="utf-8"))
    assert report["benchmark"] == "customer_corpus_and_fleet"
    assert report["fleet"]["vehicles_count"] == 2
    assert report["fleet"]["sessions_count"] == 8
    assert report["fleet"]["status_counts"] == {"normal": 1, "anomaly": 6, "check_failed": 1}
    assert set(report) >= {"corpus", "fleet", "pairs", "questions"}


def test_unique_pairs_metrics_and_toir_validation(demo_db: Path, vehicles_path: Path) -> None:
    report = run_benchmark(demo_db, vehicles_path)
    pairs = report["pairs"]

    # Из 6 сессий с anomaly две относятся к (УЧ-ДВС-А, F01), поэтому уникальных пар 5.
    assert pairs["total"] == 5
    # Применимую процедуру (check/repair) находят (УЧ-ДВС-А, F01) и (УЧ-ДВС-А, DEMO_UNCLASSIFIED_SOUND).
    assert pairs["with_procedure"] == {"value": 0.4, "n": 2, "of": 5}
    # В отказ или ручную дефектовку уходят (УЧ-ДВС-А, F02), (УЧ-ДВС-А, F09) и (УЧ-ДВС-В, F01).
    assert pairs["manual_or_abstain"] == {"value": 0.6, "n": 3, "of": 5}
    assert pairs["abstained"] == {"value": 0.4, "n": 2, "of": 5}
    assert pairs["manual_defect_with_general_citations"] == {"value": 0.2, "n": 1, "of": 5}
    # В Mock ТОиР проходит только (УЧ-ДВС-А, F01), так как DEMO_UNCLASSIFIED_SOUND не входит в F01..F14.
    assert pairs["toir_transferable"] == {"value": 0.2, "n": 1, "of": 5}

    by_key = {(row["engine_model"], row["anomaly_type"]): row for row in pairs["rows"]}
    f01_row = by_key[("УЧ-ДВС-А", "F01")]
    assert f01_row["has_procedure"] is True
    assert f01_row["toir_transferable"] is True
    assert f01_row["procedure_sources"] == [{"document_id": "demo-manual-a", "pdf_page": 4}]
    assert f01_row["toir_references"] == [
        {"manual": "Руководство по ремонту двигателя УЧ-ДВС-А", "pdf_page": 4}
    ]

    demo_row = by_key[("УЧ-ДВС-А", "DEMO_UNCLASSIFIED_SOUND")]
    assert demo_row["has_procedure"] is True
    assert demo_row["toir_transferable"] is False
    assert "F01…F14" in (demo_row["toir_rejection_reason"] or "")

    f02_row = by_key[("УЧ-ДВС-А", "F02")]
    assert f02_row["disposition"] == "answer"
    assert f02_row["has_procedure"] is False
    assert f02_row["toir_transferable"] is False

    lat = pairs["latency_ms"]
    assert 0.0 <= lat["p50"] <= lat["p95"] <= lat["max"]


def test_builtin_control_questions_and_custom_questions_metrics(
    demo_db: Path, vehicles_path: Path
) -> None:
    assert len(CONTROL_QUESTIONS) >= 15
    abstain_cases = [case for case in CONTROL_QUESTIONS if case.expected_disposition == "abstain"]
    answer_cases = [case for case in CONTROL_QUESTIONS if case.expected_disposition == "answer"]
    assert len(abstain_cases) >= 5
    assert len(answer_cases) >= 15

    # На синтетическом корпусе срабатывают как PASS, так и ABSTAIN и MISS.
    default_report = run_benchmark(demo_db, vehicles_path)
    q_counts = default_report["questions"]["counts"]
    assert q_counts["PASS"] >= 3
    assert q_counts["ABSTAIN"] == len(abstain_cases)
    assert q_counts["MISS"] >= 1
    assert sum(q_counts.values()) == len(CONTROL_QUESTIONS)

    for row in default_report["questions"]["rows"]:
        if row["verdict"] == "PASS":
            assert row["document_id"] == "demo-manual-a"
            assert isinstance(row["pdf_page"], int) and row["pdf_page"] >= 1
        elif row["verdict"] == "ABSTAIN":
            assert row["document_id"] is None
            assert row["pdf_page"] is None

    # Точечная проверка расчёта долей PASS / ABSTAIN / MISS на контролируемом наборе из 3 вопросов.
    custom = (
        QuestionCase(
            case_id="T01",
            category="зазоры",
            engine_model="УЧ-ДВС-А",
            anomaly_code="F01",
            question="Какой тепловой зазор впускного клапана?",
            expected_disposition="answer",
        ),
        QuestionCase(
            case_id="T02",
            category="отсутствующий факт",
            engine_model="УЧ-ДВС-А",
            anomaly_code="F01",
            question="Какое давление в шинах передней оси?",
            expected_disposition="abstain",
        ),
        QuestionCase(
            case_id="T03",
            category="моменты",
            engine_model="УЧ-ДВС-А",
            anomaly_code="F01",
            question="Какой момент затяжки шатунных болтов?",
            expected_disposition="answer",
        ),
    )
    custom_report = run_benchmark(demo_db, vehicles_path, questions=custom)
    questions = custom_report["questions"]
    assert questions["counts"] == {"PASS": 1, "ABSTAIN": 1, "MISS": 1}
    assert questions["pass"] == {"value": 0.5, "n": 1, "of": 2}
    assert questions["abstain"] == {"value": 1.0, "n": 1, "of": 1}
    assert questions["miss"] == {"value": 0.333, "n": 1, "of": 3}

    md = format_markdown(custom_report)
    assert "| T01 | зазоры | УЧ-ДВС-А |" in md
    assert "| PASS | demo-manual-a | 5 |" in md
    assert "| ABSTAIN | — | — |" in md
    assert "| MISS | — | — |" in md

    assert percentile([], 0.5) == 0.0
    assert percentile([10.0, 20.0, 30.0, 40.0, 100.0], 0.5) == 30.0
    assert percentile([10.0, 20.0, 30.0, 40.0, 100.0], 0.95) == 100.0
