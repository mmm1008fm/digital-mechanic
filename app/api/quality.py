"""Живой прогон учебного эталона через ответчик стенда: честные цифры на экране.

Вопросы эталона идут тем же путём, что вопрос механика (`manual_answerer`), на
той же базе руководств. Ничего не сохраняется. Если на стенде не учебный корпус
или в сборке нет каталога `quality`, маршрут сообщает, что эталона нет.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter

from app.api.manuals import pdf_url
from app.api.questions import ManualAnswerer
from app.diagnostics.adapter import DemoAdapter
from app.knowledge.registry import KnowledgeStore

GOLD_DIR = Path(__file__).resolve().parents[2] / "quality" / "gold"
SPLITS = {"tune": "demo-tune.json", "holdout": "demo-holdout.json"}
SPLIT_TITLES = {"tune": "Вопросы, на которых настраивали помощника", "holdout": "Новые вопросы, которых помощник не видел"}
SCOPE = (
    "Вопросы и руководства учебные, правильные ответы моторист не проверял. "
    "Новые вопросы при настройке помощника не использовались."
)


def _share(numerator: int, denominator: int) -> dict:
    return {"n": numerator, "of": denominator}


def _pages(store: KnowledgeStore, evidence_ids: list[str]) -> list[dict]:
    rows = store.evidence(evidence_ids)
    seen, pages = set(), []
    for evidence_id in evidence_ids:
        row = rows.get(evidence_id)
        if row is None:
            continue
        key = (row["document_id"], row["revision"], row["pdf_page"])
        if key in seen:
            continue
        seen.add(key)
        pages.append(
            {
                "document_id": row["document_id"],
                "revision": row["revision"],
                "pdf_page": row["pdf_page"],
                "printed_page": row["printed_page"],
                "url": pdf_url(row["document_id"], row["revision"], row["pdf_page"]),
            }
        )
    return pages


def run_split(store: KnowledgeStore, answer: ManualAnswerer, split: str) -> dict | None:
    """Прогон одной части эталона. None, если эталон к этой базе не относится."""
    from quality.measure_b1 import check_case  # каталога quality может не быть в образе стенда

    gold = json.loads((GOLD_DIR / SPLITS[split]).read_text(encoding="utf-8"))
    needed = sorted({e for case in gold["cases"] for group in case["evidence_sets"] for e in group})
    if len(store.evidence(needed)) != len(needed):
        return None
    base = DemoAdapter().get_result("demo-vehicle-01", "demo-session-002")
    rows, skipped = [], []
    started = time.perf_counter()
    for case in gold["cases"]:
        if case["engine_model"] is None:
            skipped.append({"case_id": case["case_id"], "question": case["question"]})
            continue
        result = base.model_copy(update={"engine_model": case["engine_model"]})
        response = answer(store, result, case["question"]).model_dump()
        checked = check_case(case, response)
        cited = [item["citation_id"] for item in response["citations"]]
        expected_ids = case["evidence_sets"][0] if case["evidence_sets"] else []
        rows.append(
            {
                "case_id": case["case_id"],
                "group": case["group"],
                "engine_model": case["engine_model"],
                "question": case["question"],
                "expected": case["expected_disposition"],
                "got": response["disposition"],
                "message": response["message"],
                "claims": [claim["text"] for claim in response["claims"]],
                "ok": checked["disposition_ok"]
                and checked["evidence_complete"] is not False
                and checked["norm_ok"] is not False
                and not checked["critical"],
                "disposition_ok": checked["disposition_ok"],
                "evidence_complete": checked["evidence_complete"],
                "norm_ok": checked["norm_ok"],
                "critical": checked["critical"],
                "cited_pages": _pages(store, cited),
                "expected_pages": _pages(store, expected_ids),
            }
        )
    elapsed = (time.perf_counter() - started) * 1000
    answers = [row for row in rows if row["expected"] == "answer"]
    with_norm = {case["case_id"] for case in gold["cases"] if case.get("expected_norm")}
    norms = [row for row in rows if row["case_id"] in with_norm]
    return {
        "split": split,
        "title": SPLIT_TITLES[split],
        "cases": len(rows),
        "elapsed_ms": round(elapsed, 1),
        "summary": {
            "answer": _share(sum(row["disposition_ok"] for row in answers), len(answers)),
            "clarify": _share(
                sum(row["disposition_ok"] for row in rows if row["expected"] == "clarify"),
                sum(row["expected"] == "clarify" for row in rows),
            ),
            "abstain": _share(
                sum(row["disposition_ok"] for row in rows if row["expected"] == "abstain"),
                sum(row["expected"] == "abstain" for row in rows),
            ),
            "evidence_complete": _share(sum(bool(row["evidence_complete"]) for row in answers), len(answers)),
            "norm": _share(sum(bool(row["norm_ok"]) for row in norms), len(norms)),
            "critical": _share(sum(bool(row["critical"]) for row in rows), len(rows)),
        },
        "skipped_no_vehicle": skipped,
        "rows": rows,
    }


def quality_router(store: KnowledgeStore, answer: ManualAnswerer, with_cards: bool) -> APIRouter:
    router = APIRouter(prefix="/api/quality", tags=["Качество"])

    @router.get("/run")
    def run(split: Literal["tune", "holdout", "all"] = "all") -> dict:
        """Прогнать эталон через ответчик стенда прямо сейчас."""
        wanted = list(SPLITS) if split == "all" else [split]
        unavailable = {
            "available": False,
            "reason": "Для руководств на этом стенде эталон вопросов не размечен. Прогон доступен на учебном корпусе.",
            "splits": [],
        }
        if not all((GOLD_DIR / SPLITS[name]).is_file() for name in wanted):
            return unavailable
        try:
            parts = [run_split(store, answer, name) for name in wanted]
        except ImportError:
            return unavailable
        if any(part is None for part in parts):
            return unavailable
        return {
            "available": True,
            "scope": SCOPE,
            "answerer": "Короткие дословные выдержки из руководства, при отказе карточки проверенных фактов" if with_cards
            else "Короткие дословные выдержки из руководства, без карточек",
            "splits": parts,
        }

    return router
