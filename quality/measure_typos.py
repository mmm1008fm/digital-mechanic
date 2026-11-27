"""Устойчивость ответчика стенда к опечаткам и неверной раскладке.

    uv run python -m quality.measure_typos --out quality/reports/typos-demo.json

Каждый вопрос эталона портится тремя способами, одинаково при каждом запуске:
пропущена буква в самом длинном слове, переставлены две соседние буквы в нём же,
весь вопрос набран в латинской раскладке. Сравнивается доля правильных исходов
без исправления и с ним. Вопросы без порчи идут для сверки: исправление не должно
их менять.
"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
from pathlib import Path

from app.api.questions import manual_answerer
from app.diagnostics.adapter import DemoAdapter
from app.knowledge.registry import KnowledgeStore
from app.knowledge.spelling import TO_LATIN
from quality.measure_b0 import DEMO_MANIFEST, git_commit, share
from quality.measure_b1 import DEMO_CARDS, check_case

GOLD = Path(__file__).resolve().parent / "gold"
WORD = re.compile(r"[а-яё]{6,}", re.IGNORECASE)


def _longest(question: str) -> re.Match | None:
    return max(WORD.finditer(question), key=lambda match: len(match.group(0)), default=None)


def drop_letter(question: str) -> str | None:
    found = _longest(question)
    if found is None:
        return None
    word = found.group(0)
    middle = len(word) // 2
    return question[: found.start()] + word[:middle] + word[middle + 1 :] + question[found.end() :]


def swap_letters(question: str) -> str | None:
    found = _longest(question)
    if found is None:
        return None
    word = found.group(0)
    middle = len(word) // 2
    if word[middle - 1] == word[middle]:
        middle += 1
    swapped = word[: middle - 1] + word[middle] + word[middle - 1] + word[middle + 1 :]
    return question[: found.start()] + swapped + question[found.end() :]


def wrong_layout(question: str) -> str | None:
    # Вопрос с латиницей, цифрами или знаками, которые в другой раскладке дают буквы, так не набирают целиком.
    if re.search(r"[A-Za-z0-9·°«»—–]", question):
        return None
    return question.translate(TO_LATIN)


VARIANTS = {
    "без порчи": lambda question: question,
    "пропущена буква": drop_letter,
    "переставлены буквы": swap_letters,
    "латинская раскладка": wrong_layout,
}


def measure(store: KnowledgeStore, cases: list[dict]) -> dict:
    base = DemoAdapter().get_result("demo-vehicle-01", "demo-session-002")
    answerers = {"без исправления": manual_answerer(DEMO_CARDS, fix_typos=False), "с исправлением": manual_answerer(DEMO_CARDS)}
    table, rows = {}, []
    for variant, spoil in VARIANTS.items():
        counts = {name: [0, 0, 0] for name in answerers}  # верный исход, критические, всего
        for case in cases:
            question = spoil(case["question"])
            if question is None:
                continue
            result = base.model_copy(update={"engine_model": case["engine_model"]})
            row = {"case_id": case["case_id"], "variant": variant, "question": question, "expected": case["expected_disposition"]}
            for name, respond in answerers.items():
                checked = check_case(case, respond(store, result, question).model_dump())
                good = checked["disposition_ok"] and checked["evidence_complete"] is not False
                counts[name][0] += good
                counts[name][1] += bool(checked["critical"])
                counts[name][2] += 1
                row[name] = {"got": checked["got"], "ok": good, "critical": checked["critical"]}
            rows.append(row)
        table[variant] = {
            name: {"ok": share(ok, total), "critical": share(critical, total)} for name, (ok, critical, total) in counts.items()
        }
    return {"table": table, "rows": rows}


def main() -> None:
    parser = argparse.ArgumentParser(prog="quality.measure_typos")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    cases = [
        case
        for name in ("demo-tune.json", "demo-holdout.json")
        for case in json.loads((GOLD / name).read_text(encoding="utf-8"))["cases"]
        if case["engine_model"]
    ]
    with tempfile.TemporaryDirectory() as directory:
        store = KnowledgeStore(Path(directory) / "knowledge.sqlite3")
        store.initialize()
        store.import_manifest(DEMO_MANIFEST)
        report = {"commit": git_commit(), "cases": len(cases), **measure(store, cases)}
    if args.out:
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["table"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
