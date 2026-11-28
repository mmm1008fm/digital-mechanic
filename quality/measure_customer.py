"""Воспроизводимый бенчмарк качества на внешнем корпусе руководств и парке ТС заказчика.

    uv run --locked python -m quality.measure_customer \
        --db /home/mmm/dm-night-factory/customer_data/knowledge.sqlite3 \
        --vehicles /home/mmm/dm-night-factory/customer_data/mock/neurodvs_hackathon_mock_2026-11-16/data/vehicles.json

Прогоняет:
1. Все уникальные пары `(engine_model, anomaly_type)` из `--vehicles`: считает долю пар
   с применимой процедурой и цитатами, долю отказов / ручной дефектовки, долю заявок,
   проходящих `ticket_request(...)` для Mock ТОиР, и задержки `p50` / `p95`.
2. Встроенный контрольный набор из 22 типовых вопросов моториста (17 вопросов по зазорам,
   моментам затяжки, давлению масла, температуре ОЖ, перегону своим ходом и цеховому
   жаргону + 5 заведомо отсутствующих вопросов для проверки честного отказа) с таблицей
   `PASS` / `ABSTAIN` / `MISS`, документом и `pdf_page`.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.diagnostics.assessment import CardSet, load_cards, manual_assessor
from app.diagnostics.models import AudioQuality, DiagnosticResult
from app.diagnostics.questions import answer_question
from app.knowledge.registry import SCHEMA_VERSION, KnowledgeStore
from app.workorders.context import Actor
from app.workorders.draft import build_draft, confirm_draft, engine_manuals
from app.workorders.toir import NotTransferable, ticket_request

ROOT = Path(__file__).resolve().parents[1]
BENCHMARK_ACTOR = Actor(fleet_id="benchmark-fleet", actor_id="benchmark-mechanic")


@dataclass(frozen=True)
class QuestionCase:
    case_id: str
    category: str
    engine_model: str
    anomaly_code: str
    question: str
    expected_disposition: str  # "answer" | "abstain"


# Встроенный контрольный набор: 17 вопросов с ответом в руководствах + 5 заведомо отсутствующих.
CONTROL_QUESTIONS: tuple[QuestionCase, ...] = (
    # Зазоры
    QuestionCase(
        case_id="Q01",
        category="зазоры",
        engine_model="ЯМЗ-236М2",
        anomaly_code="F01",
        question="Какой тепловой зазор впускного клапана?",
        expected_disposition="answer",
    ),
    QuestionCase(
        case_id="Q02",
        category="зазоры",
        engine_model="ЗМЗ-5234.10",
        anomaly_code="F01",
        question="Какой зазор между коромыслом и клапаном на холодном двигателе?",
        expected_disposition="answer",
    ),
    QuestionCase(
        case_id="Q03",
        category="зазоры / жаргон",
        engine_model="ЯМЗ-236М2",
        anomaly_code="F01",
        question="Какой осевой люфт коленвала?",
        expected_disposition="answer",
    ),
    # Моменты затяжки
    QuestionCase(
        case_id="Q04",
        category="моменты",
        engine_model="ЯМЗ-236М2",
        anomaly_code="F01",
        question="Какой момент окончательной затяжки болтов головки цилиндров?",
        expected_disposition="answer",
    ),
    QuestionCase(
        case_id="Q05",
        category="моменты",
        engine_model="ЯМЗ-536",
        anomaly_code="F01",
        question="Какой момент затяжки болтов крепления маховика?",
        expected_disposition="answer",
    ),
    QuestionCase(
        case_id="Q06",
        category="моменты",
        engine_model="ЗМЗ-40904.10",
        anomaly_code="F01",
        question="Какой момент затяжки свечей зажигания?",
        expected_disposition="answer",
    ),
    QuestionCase(
        case_id="Q07",
        category="моменты",
        engine_model="ЗМЗ-5234.10",
        anomaly_code="F01",
        question="Какой момент затяжки свечей зажигания?",
        expected_disposition="answer",
    ),
    # Давление масла
    QuestionCase(
        case_id="Q08",
        category="давление масла",
        engine_model="ЯМЗ-236М2",
        anomaly_code="F02",
        question="Какое давление масла на холостом ходу?",
        expected_disposition="answer",
    ),
    QuestionCase(
        case_id="Q09",
        category="давление масла",
        engine_model="ЯМЗ-536",
        anomaly_code="F02",
        question="Какое давление масла в системе смазки прогретого двигателя?",
        expected_disposition="answer",
    ),
    QuestionCase(
        case_id="Q10",
        category="давление масла",
        engine_model="ЗМЗ-40904.10",
        anomaly_code="F02",
        question="При каком давлении масла загорается сигнализатор аварийного давления?",
        expected_disposition="answer",
    ),
    # Температура ОЖ и жаргон (ОЖ, тосол, ГБЦ, помпа)
    QuestionCase(
        case_id="Q11",
        category="температура ОЖ / жаргон",
        engine_model="ЯМЗ-536",
        anomaly_code="F03",
        question="Какая рабочая температура ОЖ на выходе из двигателя?",
        expected_disposition="answer",
    ),
    QuestionCase(
        case_id="Q12",
        category="температура ОЖ / жаргон",
        engine_model="ЯМЗ-236М2",
        anomaly_code="F03",
        question="Какая допустимая температура ОЖ на выходе из двигателя?",
        expected_disposition="answer",
    ),
    QuestionCase(
        case_id="Q13",
        category="температура ОЖ / жаргон",
        engine_model="ЗМЗ-5234.10",
        anomaly_code="F03",
        question="Какая температура тосола в системе охлаждения?",
        expected_disposition="answer",
    ),
    QuestionCase(
        case_id="Q14",
        category="жаргон",
        engine_model="ЗМЗ-40905.10",
        anomaly_code="F03",
        question="Из-за чего прогорание прокладки ГБЦ?",
        expected_disposition="answer",
    ),
    QuestionCase(
        case_id="Q15",
        category="жаргон",
        engine_model="ЗМЗ-40904.10",
        anomaly_code="F04",
        question="Какой прогиб ремня помпы?",
        expected_disposition="answer",
    ),
    # Перегон своим ходом
    QuestionCase(
        case_id="Q16",
        category="перегон своим ходом",
        engine_model="ЯМЗ-236М2",
        anomaly_code="F02",
        question="Можно ли доехать до базы своим ходом?",
        expected_disposition="answer",
    ),
    QuestionCase(
        case_id="Q17",
        category="перегон своим ходом",
        engine_model="ЯМЗ-536",
        anomaly_code="F03",
        question="Можно ли ехать дальше своим ходом?",
        expected_disposition="answer",
    ),
    # 5 заведомо отсутствующих вопросов для проверки честного отказа
    QuestionCase(
        case_id="Q18",
        category="отсутствующий факт",
        engine_model="ЯМЗ-236М2",
        anomaly_code="F01",
        question="Какое давление в шинах передней оси?",
        expected_disposition="abstain",
    ),
    QuestionCase(
        case_id="Q19",
        category="отсутствующий факт",
        engine_model="ЯМЗ-536",
        anomaly_code="F01",
        question="Как настроить Bluetooth в магнитоле кабины?",
        expected_disposition="abstain",
    ),
    QuestionCase(
        case_id="Q20",
        category="отсутствующий факт",
        engine_model="ЗМЗ-40904.10",
        anomaly_code="F01",
        question="Какой объём фреона заправлять в кондиционер салона?",
        expected_disposition="abstain",
    ),
    QuestionCase(
        case_id="Q21",
        category="отсутствующий факт",
        engine_model="ЗМЗ-5234.10",
        anomaly_code="F01",
        question="Какой момент затяжки стремянок задней рессоры?",
        expected_disposition="abstain",
    ),
    QuestionCase(
        case_id="Q22",
        category="отсутствующий факт",
        engine_model="ЯМЗ-236М2",
        anomaly_code="F01",
        question="Какая толщина тормозных колодок стояночного тормоза?",
        expected_disposition="abstain",
    ),
)


def git_commit() -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def share(numerator: int, denominator: int) -> dict[str, Any]:
    return {
        "value": round(numerator / denominator, 3) if denominator else None,
        "n": numerator,
        "of": denominator,
    }


def percentile(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if q == 0.5:
        return round(float(statistics.median(ordered)), 2)
    index = max(0, math.ceil(len(ordered) * q) - 1)
    return round(float(ordered[index]), 2)


def latency_summary(values: Sequence[float]) -> dict[str, float]:
    if not values:
        return {"p50": 0.0, "p95": 0.0, "max": 0.0}
    return {
        "p50": percentile(values, 0.50),
        "p95": percentile(values, 0.95),
        "max": round(float(max(values)), 2),
    }


def corpus_info(store: KnowledgeStore) -> tuple[dict[str, Any], dict[str, dict[str, str]]]:
    """Сводка по базе руководств и карта утверждённых документов по моделям двигателей."""
    documents: list[dict[str, Any]] = []
    approved_by_model: dict[str, dict[str, str]] = {}
    with store.connect() as database:
        doc_rows = database.execute(
            "SELECT document_id, revision, title, status, sha256, page_count "
            "FROM documents ORDER BY document_id, revision"
        ).fetchall()
        fragments_count = database.execute("SELECT COUNT(*) FROM fragments").fetchone()[0]
        for row in doc_rows:
            models = [
                item[0]
                for item in database.execute(
                    "SELECT engine_model FROM document_models WHERE document_id = ? AND revision = ? "
                    "ORDER BY engine_model",
                    (row["document_id"], row["revision"]),
                ).fetchall()
            ]
            documents.append(
                {
                    "document_id": row["document_id"],
                    "revision": row["revision"],
                    "title": row["title"],
                    "status": row["status"],
                    "sha256": row["sha256"],
                    "page_count": row["page_count"],
                    "engine_models": models,
                }
            )
            if row["status"] == "approved":
                for model in models:
                    approved_by_model.setdefault(model, {})[row["document_id"]] = row["title"]
    summary = {
        "documents_count": len(documents),
        "approved_documents_count": sum(doc["status"] == "approved" for doc in documents),
        "fragments_count": fragments_count,
        "engine_models": sorted(approved_by_model),
        "documents": documents,
    }
    return summary, approved_by_model


def collect_fleet_and_pairs(
    vehicles_data: dict[str, Any],
) -> tuple[dict[str, Any], list[tuple[str, str, str, dict[str, Any]]]]:
    """Собирает статистику парка ТС и уникальные пары `(engine_model, anomaly_type)`."""
    vehicles = vehicles_data.get("vehicles", [])
    status_counts: dict[str, int] = {}
    engine_models: set[str] = set()
    unique_pairs: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
    sessions_count = 0

    for vehicle in vehicles:
        vehicle_id = str(vehicle["vehicle_id"])
        engine_model = str(vehicle["engine_model"])
        engine_models.add(engine_model)
        for session in vehicle.get("sessions", []):
            sessions_count += 1
            status = str(session.get("status") or "normal")
            status_counts[status] = status_counts.get(status, 0) + 1
            anomaly_type = session.get("anomaly_type") or session.get("anomaly_code")
            if status == "anomaly" and anomaly_type:
                key = (engine_model, str(anomaly_type))
                if key not in unique_pairs:
                    unique_pairs[key] = (vehicle_id, session)

    ordered_pairs = [
        (engine_model, anomaly_type, vehicle_id, session)
        for (engine_model, anomaly_type), (vehicle_id, session) in sorted(unique_pairs.items())
    ]
    fleet = {
        "vehicles_count": len(vehicles),
        "sessions_count": sessions_count,
        "status_counts": status_counts,
        "engine_models": sorted(engine_models),
    }
    return fleet, ordered_pairs


def measure_pairs(
    store: KnowledgeStore,
    vehicles_data: dict[str, Any],
    approved_by_model: dict[str, dict[str, str]],
    cards: CardSet | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Оценивает все уникальные пары `(engine_model, anomaly_type)` из `vehicles.json`."""
    fleet, ordered_pairs = collect_fleet_and_pairs(vehicles_data)
    loaded_cards = cards or load_cards()
    assessor = manual_assessor(store, loaded_cards)
    default_model_version = str(vehicles_data.get("model_version") or "mock-v1")

    rows: list[dict[str, Any]] = []
    timings: list[float] = []

    for engine_model, anomaly_type, vehicle_id, session in ordered_pairs:
        session_id = str(session.get("session_id") or "S-0001")
        raw_title = (session.get("anomaly_title") or "").strip()
        card_title = loaded_cards.cards[anomaly_type].title if anomaly_type in loaded_cards.cards else None
        anomaly_title = raw_title or card_title
        description = (session.get("description") or "").strip()
        diagnostic = DiagnosticResult(
            schema_version="1.0-draft",
            source="neurodvs",
            result_id=f"benchmark:{vehicle_id}:{session_id}:{engine_model}:{anomaly_type}",
            session_id=session_id,
            vehicle_id=vehicle_id,
            engine_model=engine_model,
            status="anomaly",
            model_version=str(session.get("model_version") or default_model_version),
            anomaly_code=anomaly_type,
            anomaly_title=anomaly_title,
            anomaly_score=float(session["anomaly_score"]) if session.get("anomaly_score") is not None else 0.8,
            confidence=float(session["confidence"]) if session.get("confidence") is not None else 0.8,
            audio_quality=AudioQuality(status="pass", reason_code=None),
            observations=[description] if description else [],
            failure_code=None,
        )

        started = time.perf_counter()
        answer = assessor(diagnostic)
        manuals = engine_manuals(store, engine_model)
        draft = build_draft(diagnostic, answer, comment=None, priority=None, manuals=manuals)
        confirmed = confirm_draft(diagnostic, draft, revision=1, actor=BENCHMARK_ACTOR)
        has_procedure = any(bool(check.citations) for check in draft.checks)

        model_manuals = approved_by_model.get(engine_model, {})
        try:
            ticket = ticket_request(confirmed.model_dump(mode="json"), diagnostic, model_manuals)
            toir_ok = True
            toir_reason = None
            references = [
                {"manual": ref.manual, "pdf_page": ref.pdf_page} for ref in ticket.references
            ]
        except NotTransferable as error:
            toir_ok = False
            toir_reason = error.reason
            references = []
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        timings.append(elapsed_ms)

        cited_sources = []
        seen_sources: set[tuple[str, int]] = set()
        for check in draft.checks:
            for citation in check.citations:
                source_key = (citation.document_id, citation.pdf_page)
                if source_key not in seen_sources:
                    seen_sources.add(source_key)
                    cited_sources.append(
                        {"document_id": citation.document_id, "pdf_page": citation.pdf_page}
                    )

        rows.append(
            {
                "engine_model": engine_model,
                "anomaly_type": anomaly_type,
                "anomaly_title": anomaly_title,
                "vehicle_id": vehicle_id,
                "session_id": session_id,
                "disposition": answer.disposition,
                "claims_count": len(answer.claims),
                "citations_count": len(answer.citations),
                "has_procedure": has_procedure,
                "draft_priority": draft.priority,
                "toir_transferable": toir_ok,
                "toir_rejection_reason": toir_reason,
                "procedure_sources": cited_sources,
                "toir_references": references,
                "latency_ms": elapsed_ms,
            }
        )

    total = len(rows)
    with_procedure = sum(row["has_procedure"] for row in rows)
    manual_or_abstain = total - with_procedure
    assessed_with_citations = sum(
        row["disposition"] == "answer" and row["citations_count"] > 0 for row in rows
    )
    abstained = sum(row["disposition"] != "answer" for row in rows)
    manual_with_general_citations = sum(
        row["disposition"] == "answer" and not row["has_procedure"] for row in rows
    )
    toir_transferable = sum(row["toir_transferable"] for row in rows)

    pairs_report = {
        "total": total,
        "with_procedure": share(with_procedure, total),
        "manual_or_abstain": share(manual_or_abstain, total),
        "assessed_with_citations": share(assessed_with_citations, total),
        "abstained": share(abstained, total),
        "manual_defect_with_general_citations": share(manual_with_general_citations, total),
        "toir_transferable": share(toir_transferable, total),
        "latency_ms": latency_summary(timings),
        "rows": rows,
    }
    return fleet, pairs_report


def _resolve_question_context(
    case: QuestionCase,
    approved_models: set[str],
    fallback_model: str | None,
    fallback_anomaly: str,
) -> tuple[str, str]:
    """Если база синтетическая (например, учебный корпус в unit-тестах), подставляет модель стенда."""
    if case.engine_model in approved_models or fallback_model is None:
        return case.engine_model, case.anomaly_code
    return fallback_model, fallback_anomaly


def measure_questions(
    store: KnowledgeStore,
    approved_by_model: dict[str, dict[str, str]],
    fleet_pairs: Sequence[dict[str, Any]] = (),
    questions: Sequence[QuestionCase] = CONTROL_QUESTIONS,
    cards: CardSet | None = None,
) -> dict[str, Any]:
    """Прогоняет контрольный набор вопросов моториста и строит таблицу PASS / ABSTAIN / MISS."""
    loaded_cards = cards or load_cards()
    approved_models = set(approved_by_model)
    fallback_model = sorted(approved_models)[0] if approved_models else None
    fallback_anomaly = "DEMO_UNCLASSIFIED_SOUND"
    for row in fleet_pairs:
        if row["engine_model"] == fallback_model and row["anomaly_type"] in loaded_cards.cards:
            fallback_anomaly = row["anomaly_type"]
            break

    rows: list[dict[str, Any]] = []
    timings: list[float] = []

    for case in questions:
        engine_model, anomaly_code = _resolve_question_context(
            case, approved_models, fallback_model, fallback_anomaly
        )
        diagnostic = DiagnosticResult(
            schema_version="1.0-draft",
            source="neurodvs",
            result_id=f"benchmark:question:{case.case_id}",
            session_id=f"Q-{case.case_id}",
            vehicle_id="BENCHMARK-VEHICLE",
            engine_model=engine_model,
            status="anomaly",
            model_version="mock-v1",
            anomaly_code=anomaly_code,
            anomaly_score=0.8,
            confidence=0.8,
            audio_quality=AudioQuality(status="pass", reason_code=None),
            observations=["Контрольный вопрос бенчмарка"],
            failure_code=None,
        )

        started = time.perf_counter()
        answer = answer_question(store, diagnostic, case.question, cards=loaded_cards)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        timings.append(elapsed_ms)

        citations = [
            {
                "document_id": citation.document_id,
                "document_revision": citation.document_revision,
                "pdf_page": citation.pdf_page,
                "printed_page": citation.printed_page,
                "excerpt": citation.excerpt,
            }
            for citation in answer.citations
        ]
        documents = list(dict.fromkeys(item["document_id"] for item in citations))
        pdf_pages = list(dict.fromkeys(item["pdf_page"] for item in citations))

        if case.expected_disposition == "answer":
            if answer.disposition == "answer" and citations:
                verdict = "PASS"
                ok = True
            else:
                verdict = "MISS"
                ok = False
        else:
            if answer.disposition == "abstain" and not citations:
                verdict = "ABSTAIN"
                ok = True
            else:
                verdict = "MISS"
                ok = False

        excerpt_preview = citations[0]["excerpt"] if citations else answer.message
        rows.append(
            {
                "case_id": case.case_id,
                "category": case.category,
                "engine_model": engine_model,
                "anomaly_code": anomaly_code,
                "question": case.question,
                "expected_disposition": case.expected_disposition,
                "got_disposition": answer.disposition,
                "verdict": verdict,
                "ok": ok,
                "document_id": ", ".join(documents) if documents else None,
                "pdf_page": pdf_pages[0] if pdf_pages else None,
                "pdf_pages": pdf_pages,
                "citations": citations,
                "excerpt": excerpt_preview,
                "latency_ms": elapsed_ms,
            }
        )

    total = len(rows)
    expected_answer = sum(row["expected_disposition"] == "answer" for row in rows)
    expected_abstain = sum(row["expected_disposition"] == "abstain" for row in rows)
    pass_count = sum(row["verdict"] == "PASS" for row in rows)
    abstain_count = sum(row["verdict"] == "ABSTAIN" for row in rows)
    miss_count = sum(row["verdict"] == "MISS" for row in rows)

    return {
        "total": total,
        "expected_answer": expected_answer,
        "expected_abstain": expected_abstain,
        "pass": share(pass_count, expected_answer),
        "abstain": share(abstain_count, expected_abstain),
        "miss": share(miss_count, total),
        "counts": {
            "PASS": pass_count,
            "ABSTAIN": abstain_count,
            "MISS": miss_count,
        },
        "latency_ms": latency_summary(timings),
        "rows": rows,
    }


def run_benchmark(
    db_path: Path,
    vehicles_path: Path,
    questions: Sequence[QuestionCase] = CONTROL_QUESTIONS,
    cards: CardSet | None = None,
) -> dict[str, Any]:
    """Полный расчёт бенчмарка по базе руководств и файлу `vehicles.json`."""
    store = KnowledgeStore(db_path)
    vehicles_data = json.loads(vehicles_path.read_text(encoding="utf-8"))
    corpus, approved_by_model = corpus_info(store)
    fleet, pairs_report = measure_pairs(store, vehicles_data, approved_by_model, cards=cards)
    questions_report = measure_questions(
        store,
        approved_by_model,
        fleet_pairs=pairs_report["rows"],
        questions=questions,
        cards=cards,
    )
    return {
        "benchmark": "customer_corpus_and_fleet",
        "commit": git_commit(),
        "index_schema_version": SCHEMA_VERSION,
        "db_path": str(db_path),
        "vehicles_path": str(vehicles_path),
        "corpus": corpus,
        "fleet": fleet,
        "pairs": pairs_report,
        "questions": questions_report,
    }


def _short_cell(text: str, limit: int = 80) -> str:
    cleaned = " ".join(text.replace("|", "/").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


def format_markdown(report: dict[str, Any]) -> str:
    """Форматирует сводный Markdown-отчёт по результатам бенчмарка."""
    corpus = report["corpus"]
    fleet = report["fleet"]
    pairs = report["pairs"]
    questions = report["questions"]

    with_proc = pairs["with_procedure"]
    manual_or_abstain = pairs["manual_or_abstain"]
    abstained = pairs["abstained"]
    manual_general = pairs["manual_defect_with_general_citations"]
    toir = pairs["toir_transferable"]
    pair_lat = pairs["latency_ms"]

    q_pass = questions["pass"]
    q_abstain = questions["abstain"]
    q_miss = questions["miss"]
    q_lat = questions["latency_ms"]

    lines = [
        "# Бенчмарк качества на корпусе руководств и парке ТС заказчика",
        "",
        "## 1. Сводка корпуса и парка ТС",
        "",
        "| Показатель | Значение |",
        "| --- | --- |",
        f"| Документов в базе (утверждено) | {corpus['documents_count']} ({corpus['approved_documents_count']}) |",
        f"| Фрагментов в индексе | {corpus['fragments_count']} |",
        f"| Модели двигателей в базе | {', '.join(corpus['engine_models']) or '—'} |",
        f"| Транспортных средств в парке | {fleet['vehicles_count']} |",
        f"| Всего сессий диагностики | {fleet['sessions_count']} |",
        f"| Уникальных пар `(engine_model, anomaly_type)` | {pairs['total']} |",
        "",
        "## 2. Оценка уникальных пар `(engine_model, anomaly_type)` и готовность к Mock ТОиР",
        "",
        "| Метрика | Результат | Доля |",
        "| --- | --- | --- |",
        f"| Нашли применимую процедуру с цитатами (`check`/`repair`) | {with_proc['n']} / {with_proc['of']} | {with_proc['value']} |",
        f"| Ушли в отказ / ручную дефектовку | {manual_or_abstain['n']} / {manual_or_abstain['of']} | {manual_or_abstain['value']} |",
        f"| — из них: честный отказ (нет раздела в руководстве) | {abstained['n']} / {abstained['of']} | {abstained['value']} |",
        f"| — из них: ручная дефектовка (только общие сведения без процедуры) | {manual_general['n']} / {manual_general['of']} | {manual_general['value']} |",
        f"| Проходят `ticket_request(...)` для Mock ТОиР | {toir['n']} / {toir['of']} | {toir['value']} |",
        f"| Задержка оценки и сборки заявки `p50` / `p95` / `max` | {pair_lat['p50']} / {pair_lat['p95']} / {pair_lat['max']} мс | — |",
        "",
        "### Детализация по парам `(engine_model, anomaly_type)`",
        "",
        "| Двигатель | Код | Неисправность | Оценка | Процедура с цитатами | Mock ТОиР (`ticket_request`) | Документ и `pdf_page` | Задержка, мс |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]

    for row in pairs["rows"]:
        sources_text = (
            ", ".join(f"{src['document_id']} (стр. {src['pdf_page']})" for src in row["procedure_sources"])
            if row["procedure_sources"]
            else "—"
        )
        proc_label = "ДА" if row["has_procedure"] else "ОТКАЗ / РУЧНАЯ"
        toir_label = "PASS" if row["toir_transferable"] else "SKIP"
        lines.append(
            f"| {row['engine_model']} | {row['anomaly_type']} | {_short_cell(row['anomaly_title'] or '—', 45)} "
            f"| {row['disposition']} | {proc_label} | {toir_label} | {sources_text} | {row['latency_ms']} |"
        )

    lines.extend(
        [
            "",
            "## 3. Контрольный набор типовых вопросов моториста (`PASS` / `ABSTAIN` / `MISS`)",
            "",
            "| Метрика | Результат | Доля |",
            "| --- | --- | --- |",
            f"| Всего вопросов в контрольном наборе | {questions['total']} | — |",
            f"| `PASS` (найден ответ с документом и `pdf_page`) | {q_pass['n']} / {q_pass['of']} | {q_pass['value']} |",
            f"| `ABSTAIN` (честный отказ на заведомо отсутствующий вопрос) | {q_abstain['n']} / {q_abstain['of']} | {q_abstain['value']} |",
            f"| `MISS` (пропуски или неверный исход) | {q_miss['n']} / {q_miss['of']} | {q_miss['value']} |",
            f"| Задержка ответа на вопрос `p50` / `p95` / `max` | {q_lat['p50']} / {q_lat['p95']} / {q_lat['max']} мс | — |",
            "",
            "### Таблица вопросов `PASS` / `ABSTAIN` / `MISS`",
            "",
            "| ID | Категория | Двигатель | Вопрос | Статус | Документ | `pdf_page` | Выдержка / сообщение | Задержка, мс |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )

    for row in questions["rows"]:
        doc_cell = row["document_id"] or "—"
        page_cell = ", ".join(str(p) for p in row["pdf_pages"]) if row["pdf_pages"] else "—"
        lines.append(
            f"| {row['case_id']} | {row['category']} | {row['engine_model']} "
            f"| {_short_cell(row['question'], 65)} | {row['verdict']} | {doc_cell} | {page_cell} "
            f"| {_short_cell(row['excerpt'], 75)} | {row['latency_ms']} |"
        )

    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="quality.measure_customer",
        description="Воспроизводимый бенчмарк качества на корпусе руководств и 50 ТС заказчика.",
    )
    parser.add_argument("--db", type=Path, required=True, help="Путь к SQLite-базе руководств (knowledge.sqlite3)")
    parser.add_argument("--vehicles", type=Path, required=True, help="Путь к vehicles.json")
    parser.add_argument("--out-md", type=Path, help="Путь для сохранения Markdown-сводки")
    parser.add_argument("--out-json", type=Path, help="Путь для сохранения JSON-отчёта")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    report = run_benchmark(db_path=args.db, vehicles_path=args.vehicles)
    markdown = format_markdown(report)

    if args.out_md:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(markdown, encoding="utf-8")
    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(markdown, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
