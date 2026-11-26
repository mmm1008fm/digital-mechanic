"""Замер поиска B0 на эталоне.

    uv run python -m quality.measure_b0 quality/gold/demo-holdout.json --out quality/reports/b0-demo-holdout.json

Считает AnyEvidence@5 и CompleteEvidence@5 по вопросам с ответом, задержку
поиска, пропуски по типам (таблицы, продолжения таблиц, сканы, процедуры),
ложную применимость (фрагмент чужой модели или неподтверждённой редакции в
выдаче) и пустую выдачу для уточнений и отказов. Сохраняет хеши корпуса,
версию схемы индекса и коммит.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from app.knowledge.evidence import recall_at_k
from app.knowledge.registry import SCHEMA_VERSION, KnowledgeStore
from app.knowledge.search import search

ROOT = Path(__file__).resolve().parents[1]
DEMO_MANIFEST = ROOT / "app" / "knowledge" / "demo" / "manifest.json"
K = 5


def git_commit() -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def share(numerator: int, denominator: int) -> dict:
    return {"value": round(numerator / denominator, 3) if denominator else None, "n": numerator, "of": denominator}


def applicable_by_manifest(manifest_path: Path) -> dict[str, set[tuple[str, str]]]:
    """Какие редакции применимы к модели по манифесту корпуса, без обращения к коду поиска."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    result: dict[str, set[tuple[str, str]]] = {}
    for entry in manifest["documents"]:
        if entry["status"] == "approved":
            for model in entry["engine_models"]:
                result.setdefault(model, set()).add((entry["document_id"], entry["revision"]))
    return result


def corpus_hashes(manifest_path: Path) -> dict[str, str]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    return {
        f"{entry['document_id']}@{entry['revision']}": hashlib.sha256(
            (manifest_path.parent / entry["file"]).read_bytes()
        ).hexdigest()
        for entry in manifest["documents"]
    }


def measure(
    store: KnowledgeStore, gold: dict, repeats: int = 5, manifest: Path = DEMO_MANIFEST
) -> dict:
    truth = applicable_by_manifest(manifest)
    rows = []
    for case in gold["cases"]:
        model = case["engine_model"]
        timings = []
        hits = []
        for _ in range(repeats):
            started = time.perf_counter()
            hits = search(store, model, case["question"], limit=K) if model else []
            timings.append((time.perf_counter() - started) * 1000)
        ranked = [hit.evidence_id for hit in hits]
        # Ложная применимость: фрагмент редакции, не применимой к модели вопроса
        # (чужая модель, спорная или выведенная редакция). Другой подтверждённый
        # документ той же модели ошибкой не считается.
        # Истина берётся из манифеста, а не из того же фильтра, которым пользуется поиск:
        # иначе ошибка фильтра или статуса в базе осталась бы незамеченной.
        allowed = truth.get(model, set()) if model else set()
        foreign = [hit.evidence_id for hit in hits if (hit.document_id, hit.revision) not in allowed]
        needed = {evidence_id for group in case["evidence_sets"] for evidence_id in group}
        needed_rows = store.evidence(sorted(needed))
        recall = recall_at_k(ranked, case["evidence_sets"], K) if case["evidence_sets"] else None
        rows.append({
            "case_id": case["case_id"],
            "fact_id": case["fact_id"],
            "group": case["group"],
            "expected_disposition": case["expected_disposition"],
            "ranked": ranked,
            "any_at_5": recall.any_at_k if recall else None,
            "complete_at_5": recall.complete_at_k if recall else None,
            "needs_table": any(row["kind"] == "table_row" for row in needed_rows.values()),
            "needs_continuation": any(row["continued_from_page"] for row in needed_rows.values()),
            "needs_multi_page": len({row["pdf_page"] for row in needed_rows.values()}) > 1
            and all(len({needed_rows[e]["pdf_page"] for e in group}) > 1 for group in case["evidence_sets"]),
            "foreign_hits": foreign,
            "latency_ms": round(statistics.median(timings), 2),
        })
    answers = [row for row in rows if row["expected_disposition"] == "answer"]
    others = [row for row in rows if row["expected_disposition"] != "answer"]
    # Вопросы без выбранной машины поиск не вызывают и в задержку не входят.
    latencies = sorted(row["latency_ms"] for row, case in zip(rows, gold["cases"], strict=True) if case["engine_model"])

    def slice_(name, predicate):
        chosen = [row for row in answers if predicate(row)]
        return {
            "slice": name,
            "any_at_5": share(sum(row["any_at_5"] for row in chosen), len(chosen)),
            "complete_at_5": share(sum(row["complete_at_5"] for row in chosen), len(chosen)),
            "misses": [row["case_id"] for row in chosen if not row["complete_at_5"]],
        }

    return {
        "split": gold["split"],
        "k": K,
        "cases": len(rows),
        "answers": {
            "any_at_5": share(sum(row["any_at_5"] for row in answers), len(answers)),
            "complete_at_5": share(sum(row["complete_at_5"] for row in answers), len(answers)),
        },
        "slices": [
            slice_("таблицы", lambda row: row["needs_table"]),
            slice_("продолжение таблицы", lambda row: row["needs_continuation"]),
            slice_("несколько страниц", lambda row: row["needs_multi_page"]),
            slice_("абзацы и процедуры", lambda row: not row["needs_table"]),
            {"slice": "сканы", "note": "Фрагменты учебного скана не сверены и в выдачу не входят, вопросов по нему в эталоне нет, знаменатель 0."},
        ],
        "false_applicability": share(sum(bool(row["foreign_hits"]) for row in rows), len(rows)),
        "clarify_abstain_with_hits": share(sum(bool(row["ranked"]) for row in others), len(others)),
        "latency_ms": {
            "p50": round(statistics.median(latencies), 2),
            "p90": round(latencies[max(0, math.ceil(len(latencies) * 0.9) - 1)], 2),
            "max": round(latencies[-1], 2),
        },
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="quality.measure_b0")
    parser.add_argument("gold", type=Path)
    parser.add_argument("--manifest", type=Path, default=DEMO_MANIFEST)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    gold = json.loads(args.gold.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as directory:
        store = KnowledgeStore(Path(directory) / "knowledge.sqlite3")
        store.initialize()
        store.import_manifest(args.manifest)
        report = {
            "search": "B0",
            "gold": args.gold.name,
            "corpus_sha256": corpus_hashes(args.manifest),
            "index_schema_version": SCHEMA_VERSION,
            "commit": git_commit(),
            **measure(store, gold, manifest=args.manifest),
        }
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    summary = {key: report[key] for key in ("split", "cases", "answers", "false_applicability", "clarify_abstain_with_hits", "latency_ms")}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for item in report["slices"]:
        print(item)


if __name__ == "__main__":
    main()
