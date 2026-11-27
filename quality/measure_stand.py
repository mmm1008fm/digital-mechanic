"""Замер ответчика стенда (`app.diagnostics.questions.answer_question`) на эталоне.

    uv run python -m quality.measure_stand quality/gold/demo-holdout.json --out quality/reports/stand-demo-holdout.json

Стенд отвечает на вопросы механика выдержками из поиска B0 без карточек B1.
Проверки те же, что в measure_b1: исход, полный комплект доказательств в
цитатах, значение, единица и условие норматива, критические ошибки. Вопросы
без выбранной машины пропускаются: на стенде вопрос задаётся только в сеансе.
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from app.diagnostics.adapter import DemoAdapter
from app.diagnostics.questions import answer_question
from app.knowledge.answer import cards_answer
from app.knowledge.registry import KnowledgeStore
from quality.measure_b0 import DEMO_MANIFEST, git_commit, share
from quality.measure_b1 import check_case


def measure_stand(store: KnowledgeStore, gold: dict, cards_path: Path | None = None) -> dict:
    base = DemoAdapter().get_result("demo-vehicle-01", "demo-session-002")
    rows, skipped = [], []
    for case in gold["cases"]:
        if case["engine_model"] is None:
            skipped.append(case["case_id"])
            continue
        result = base.model_copy(update={"engine_model": case["engine_model"]})
        # Тот же порядок, что в маршруте вопросов: сначала карточки, если заданы, затем ответчик стенда.
        by_card = cards_answer(store, cards_path, case["engine_model"], case["question"]) if cards_path else None
        response = by_card or answer_question(store, result, case["question"]).model_dump()
        rows.append(check_case(case, response))
    answers = [row for row in rows if row["expected"] == "answer"]
    # Знаменатель как в measure_b1: все вопросы с ожидаемым нормативом, а не только те, на которые дан ответ.
    with_norm = {case["case_id"] for case in gold["cases"] if case.get("expected_norm")}
    norms = [row for row in rows if row["case_id"] in with_norm]
    return {
        "answerer": "stand: карточки B1, затем B0 и дословные выдержки" if cards_path else "stand (B0 и дословные выдержки, без карточек)",
        "gold": gold["split"],
        "commit": git_commit(),
        "cases": len(rows),
        "skipped_no_vehicle": skipped,
        "disposition_ok": {
            kind: share(
                sum(row["disposition_ok"] for row in rows if row["expected"] == kind),
                sum(row["expected"] == kind for row in rows),
            )
            for kind in ("answer", "clarify", "abstain")
        },
        "evidence_complete_in_answer": share(sum(bool(row["evidence_complete"]) for row in answers), len(answers)),
        "norm_value_unit_condition": share(sum(bool(row["norm_ok"]) for row in norms), len(norms)),
        "critical_errors": share(sum(bool(row["critical"]) for row in rows), len(rows)),
        "rows": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("gold", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--cards", type=Path, help="карточки B1 перед ответчиком стенда")
    args = parser.parse_args()
    gold = json.loads(args.gold.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as directory:
        store = KnowledgeStore(Path(directory) / "knowledge.sqlite3")
        store.initialize()
        store.import_manifest(DEMO_MANIFEST)
        report = measure_stand(store, gold, args.cards)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "rows"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
