"""Эталон вопросов через чат агента с языковой моделью: исход, источники и расход токенов.

    DIGITAL_MECHANIC_LLM_PROVIDER=anthropic uv run python -m quality.measure_chat --out quality/reports/chat-demo.json

В отличие от measure_stand (ответчик без LLM), здесь каждый вопрос идёт в `POST …/chat`
сеанса с отклонением: модель выбирает инструменты и собирает ответ, сервер проверяет,
что в ответе только дословные цитаты найденных фрагментов. Каждый прогон вызывает модель
и стоит денег: около четырёх центов за вопрос на Claude Opus 5.5.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.agent.usage import UsageStore
from quality.measure_b0 import share
from quality.measure_b1 import check_case

GOLD = Path(__file__).resolve().parent / "gold"
SESSION = "/api/vehicles/demo-vehicle-01/sessions/demo-session-002"


def main() -> None:
    parser = argparse.ArgumentParser(prog="quality.measure_chat")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    directory = Path(tempfile.mkdtemp())
    os.environ["DIGITAL_MECHANIC_KNOWLEDGE_DB"] = str(directory / "knowledge.sqlite3")
    from app.main import create_app

    rows = []
    with TestClient(create_app(db_path=directory / "app.sqlite3")) as client:
        result_id = client.get(SESSION).json()["diagnostic"]["result_id"]
        for name in ("demo-tune.json", "demo-holdout.json"):
            gold = json.loads((GOLD / name).read_text(encoding="utf-8"))
            for case in gold["cases"]:
                if case["engine_model"] != "УЧ-ДВС-А":
                    continue  # чат работает в сеансе конкретной машины, вопрос без машины или про другую задать нельзя
                started = time.perf_counter()
                reply = client.post(
                    f"{SESSION}/chat", json={"result_id": result_id, "message": case["question"], "history": []}
                ).json()
                checked = check_case(case, reply["answer"])
                rows.append({**checked, "split": gold["split"], "mode": reply["mode"],
                             "seconds": round(time.perf_counter() - started, 2)})
        usage = [row.model_dump() for row in UsageStore(directory / "app.sqlite3").summary()]
    answers = [row for row in rows if row["expected"] == "answer"]
    report = {
        "cases": len(rows),
        "modes": {mode: sum(row["mode"] == mode for row in rows) for mode in {row["mode"] for row in rows}},
        "disposition_ok": {
            kind: share(sum(r["disposition_ok"] for r in rows if r["expected"] == kind), sum(r["expected"] == kind for r in rows))
            for kind in ("answer", "clarify", "abstain")
        },
        "evidence_complete_in_answer": share(sum(bool(r["evidence_complete"]) for r in answers), len(answers)),
        "critical_errors": share(sum(bool(r["critical"]) for r in rows), len(rows)),
        "seconds_p50": sorted(r["seconds"] for r in rows)[len(rows) // 2] if rows else None,
        "usage": usage,
        "misses": [{k: r[k] for k in ("case_id", "split", "expected", "got", "critical")} for r in rows
                   if not r["disposition_ok"] or r["critical"]],
        "rows": rows,
    }
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
