"""Слепая форма оценки ответов для моториста.

    uv run python -m quality.blind_form make  --gold quality/gold/demo-tune.json \
        --answers answers.json --form form.csv --key key.json --seed 7
    uv run python -m quality.blind_form score --form form.csv --key key.json

`answers.json` — список `{case_id, mode, disposition, message, citations}`.
Форма (CSV) содержит только номер, вопрос, модель, ответ и ссылки. Режим
уходит в отдельный ключ, который оценщику не передают. Моторист заполняет
столбцы `verdict` (accept, reject, critical) и `comment`.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

VERDICTS = {"accept", "reject", "critical"}
FORM_FIELDS = ["item", "case_id", "engine_model", "question", "disposition", "answer", "citations", "verdict", "comment"]


def format_citations(citations: list[dict]) -> str:
    return "; ".join(
        f"{item['document_id']} {item['document_revision']}, стр. PDF {item['pdf_page']}"
        f" (печатная {item.get('printed_page') or 'нет'})"
        for item in citations
    )


def make_form(gold: dict, answers: list[dict], seed: int) -> tuple[list[dict], dict[str, dict]]:
    cases = {case["case_id"]: case for case in gold["cases"]}
    unknown = {answer["case_id"] for answer in answers} - set(cases)
    if unknown:
        raise ValueError(f"Нет в эталоне: {sorted(unknown)}")
    order = list(answers)
    random.Random(seed).shuffle(order)
    rows, key = [], {}
    for number, answer in enumerate(order, start=1):
        item = f"F{number:03d}"
        case = cases[answer["case_id"]]
        rows.append(
            {
                "item": item,
                "case_id": case["case_id"],
                "engine_model": case["engine_model"] or "не выбрана",
                "question": case["question"],
                "disposition": answer.get("disposition") or "нет ответа",
                "answer": answer.get("message", ""),
                "citations": format_citations(answer.get("citations", [])),
                "verdict": "",
                "comment": "",
            }
        )
        key[item] = {"case_id": case["case_id"], "mode": answer["mode"]}
    return rows, key


def score(rows: list[dict], key: dict[str, dict]) -> dict[str, dict]:
    missing = [row["item"] for row in rows if row["verdict"] not in VERDICTS]
    if missing:
        raise ValueError(f"Нет оценки или неизвестная оценка: {missing}")
    # Форма должна содержать ровно строки ключа: пропавшая или повторённая строка исказила бы долю.
    items = [row["item"] for row in rows]
    repeated = sorted({item for item in items if items.count(item) > 1})
    absent = sorted(set(key) - set(items))
    unknown = sorted(set(items) - set(key))
    if repeated or absent or unknown:
        raise ValueError(f"Форма не совпадает с ключом: повторы {repeated}, нет строк {absent}, лишние {unknown}")
    by_mode: dict[str, Counter] = defaultdict(Counter)
    for row in rows:
        by_mode[key[row["item"]]["mode"]][row["verdict"]] += 1
    return {
        mode: {
            "total": sum(counts.values()),
            "accepted": counts["accept"],
            "critical": counts["critical"],
            "accept_rate": round(counts["accept"] / sum(counts.values()), 3),
        }
        for mode, counts in sorted(by_mode.items())
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="quality.blind_form")
    commands = parser.add_subparsers(dest="command", required=True)
    maker = commands.add_parser("make")
    maker.add_argument("--gold", type=Path, required=True)
    maker.add_argument("--answers", type=Path, required=True)
    maker.add_argument("--form", type=Path, required=True)
    maker.add_argument("--key", type=Path, required=True)
    maker.add_argument("--seed", type=int, required=True)
    scorer = commands.add_parser("score")
    scorer.add_argument("--form", type=Path, required=True)
    scorer.add_argument("--key", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "make":
        gold = json.loads(args.gold.read_text(encoding="utf-8"))
        answers = json.loads(args.answers.read_text(encoding="utf-8"))
        rows, key = make_form(gold, answers, args.seed)
        with args.form.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, FORM_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        args.key.write_text(json.dumps(key, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Форма {args.form}: {len(rows)} ответов. Ключ {args.key} оценщику не передавать.")
    else:
        with args.form.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        key = json.loads(args.key.read_text(encoding="utf-8"))
        print(json.dumps(score(rows, key), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
