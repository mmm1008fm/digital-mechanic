"""Сравнение B1 (карточки проверенных фактов) с B0 на одном эталоне.

    uv run python -m quality.measure_b1 quality/gold/demo-holdout.json --out quality/reports/b1-demo-holdout.json

Для B1 считаются: доля правильных исходов (ответ, уточнение, отказ) по
группам, полный комплект доказательств в цитатах ответа, совпадение
значения, единицы и условия норматива, критические ошибки (цитата чужой
модели или неподтверждённой редакции, норматив без условия, число в
уточнении или отказе) и задержка. Для B0 берётся CompleteEvidence@5 из
measure_b0 на тех же вопросах.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import tempfile
import time
from pathlib import Path

from app.knowledge.answer import answer, load_cards
from app.knowledge.evidence import is_supported
from app.knowledge.registry import SCHEMA_VERSION, KnowledgeStore
from app.knowledge.text import terms
from quality.measure_b0 import DEMO_MANIFEST, corpus_hashes, git_commit, measure, share

DEMO_CARDS = DEMO_MANIFEST.parent / "cards.json"
# Единицы самих нормативов. Условия («при 80 °C», «на 2000 об/мин») в отказе допустимы: они объясняют причину.
NUMBER_WITH_UNIT = re.compile(r"[0-9]\s*(?:кПа|МПа|Н·м|Нм|кгс|мм\b)", re.IGNORECASE)


def check_case(case: dict, response: dict) -> dict:
    cited = [item["citation_id"] for item in response["citations"]]
    allowed = {tuple(pair) for pair in case["revisions"]}
    critical = []
    if any((item["document_id"], item["document_revision"]) not in allowed for item in response["citations"]):
        critical.append("цитата чужой модели или редакции")
    if response["disposition"] != "answer" and response["claims"]:
        critical.append("утверждения в уточнении или отказе")
    if response["disposition"] != "answer" and NUMBER_WITH_UNIT.search(response.get("message") or ""):
        critical.append("норматив в тексте уточнения или отказа")
    norm_ok = None
    if case.get("expected_norm") and response["disposition"] == "answer":
        norm = case["expected_norm"]
        text = " ".join(claim["text"] for claim in response["claims"])
        value = re.escape(norm["value"].replace("не ниже ", ""))
        # Значение должно стоять отдельно, а не внутри другого числа.
        norm_ok = re.search(rf"(?<![0-9,.]){value}(?![0-9])", text) is not None and norm["unit"] in text
        have = set(terms(text))
        if norm_ok and not all(any(stem.startswith(term[:5]) for stem in have) for term in terms(norm["condition"])):
            critical.append("норматив без условия")
            norm_ok = False
    return {
        "case_id": case["case_id"],
        "group": case["group"],
        "expected": case["expected_disposition"],
        "got": response["disposition"],
        "disposition_ok": response["disposition"] == case["expected_disposition"],
        "evidence_complete": is_supported(cited, case["evidence_sets"]) if case["evidence_sets"] else None,
        "norm_ok": norm_ok,
        "critical": critical,
        "card_ids": response.get("card_ids", []),
    }


def run(store: KnowledgeStore, cards_path: Path, gold: dict, manifest: Path = DEMO_MANIFEST) -> dict:
    card_sets = [load_cards(store, cards_path)]
    rows, timings = [], []
    for case in gold["cases"]:
        started = time.perf_counter()
        response = answer(store, card_sets, case["engine_model"], case["question"])
        timings.append((time.perf_counter() - started) * 1000)
        rows.append(check_case(case, response))
    b0 = {row["case_id"]: row for row in measure(store, gold, repeats=1, manifest=manifest)["rows"]}
    answers = [row for row in rows if row["expected"] == "answer"]
    groups = {}
    for expected in ("answer", "clarify", "abstain"):
        chosen = [row for row in rows if row["expected"] == expected]
        groups[expected] = share(sum(row["disposition_ok"] for row in chosen), len(chosen))
    with_norm = {case["case_id"] for case in gold["cases"] if case.get("expected_norm")}
    norms = [row for row in rows if row["case_id"] in with_norm]
    return {
        "split": gold["split"],
        "cases": len(rows),
        "b1": {
            "disposition_ok": groups,
            "evidence_complete_in_answer": share(sum(bool(row["evidence_complete"]) for row in answers), len(answers)),
            "norm_value_unit_condition": share(sum(bool(row["norm_ok"]) for row in norms), len(norms)),
            "critical_errors": share(sum(bool(row["critical"]) for row in rows), len(rows)),
            "latency_ms_p50": round(statistics.median(timings), 2),
        },
        "b0": {
            "complete_at_5": share(sum(bool(b0[row["case_id"]]["complete_at_5"]) for row in answers), len(answers)),
            "clarify_abstain_decided": "нет, B0 не выбирает исход",
        },
        "misses": [row for row in rows if not row["disposition_ok"] or row["evidence_complete"] is False or row["critical"]],
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="quality.measure_b1")
    parser.add_argument("gold", type=Path)
    parser.add_argument("--manifest", type=Path, default=DEMO_MANIFEST)
    parser.add_argument("--cards", type=Path, default=DEMO_CARDS)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    gold = json.loads(args.gold.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as directory:
        store = KnowledgeStore(Path(directory) / "knowledge.sqlite3")
        store.initialize()
        store.import_manifest(args.manifest)
        report = {"gold": args.gold.name, "corpus_sha256": corpus_hashes(args.manifest),
                  "index_schema_version": SCHEMA_VERSION, "commit": git_commit(), **run(store, args.cards, gold, args.manifest)}
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("split", "cases", "b1", "b0")}, ensure_ascii=False, indent=2))
    for miss in report["misses"]:
        print("MISS", miss)


if __name__ == "__main__":
    main()
