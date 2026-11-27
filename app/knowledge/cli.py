"""Командная строка базы руководств.

    uv run python -m app.knowledge.cli import app/knowledge/demo/manifest.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path

from app.api.manuals import pdf_url
from app.knowledge.registry import KnowledgeStore
from app.knowledge.rollout import activate, journal, preflight
from app.knowledge.search import search

DEFAULT_DB = Path(os.environ.get("DIGITAL_MECHANIC_KNOWLEDGE_DB", "data/knowledge.sqlite3"))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="app.knowledge.cli", description="База руководств")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import", help="Импортировать документы из manifest.json")
    importer.add_argument("manifest", type=Path)
    finder = commands.add_parser("search", help="Найти фрагменты для точной модели")
    finder.add_argument("query")
    finder.add_argument("--model", required=True, help="Точный ключ модели, например УЧ-ДВС-А")
    finder.add_argument("--limit", type=int, default=5)
    finder.add_argument("--include-under-review", action="store_true", help="Для разметки, не для ответа")
    commands.add_parser("reindex", help="Перестроить поисковый индекс")
    activator = commands.add_parser("activate", help="Активировать редакцию, прежние вывести из выдачи")
    activator.add_argument("manifest", type=Path)
    activator.add_argument("document_id")
    activator.add_argument("revision")
    activator.add_argument("--actor", required=True, help="Кто сверил редакцию")
    activator.add_argument("--reason", required=True)
    checker = commands.add_parser("preflight", help="Проверить редакцию перед активацией")
    checker.add_argument("document_id")
    checker.add_argument("revision")
    commands.add_parser("review", help="Фрагменты из OCR, которые ждут сверки мотористом")
    verifier = commands.add_parser("verify", help="Отметить фрагмент сверенным, при нужде с исправлением")
    verifier.add_argument("evidence_id")
    verifier.add_argument("--actor", required=True)
    verifier.add_argument("--cell", action="append", help="Исправленная ячейка строки таблицы, по порядку")
    verifier.add_argument("--text", help="Исправленный текст абзаца")
    history = commands.add_parser("journal", help="История активаций документа")
    history.add_argument("document_id")
    args = parser.parse_args(argv)

    store = KnowledgeStore(args.db)
    store.initialize()
    if args.command == "import":
        for result in store.import_manifest(args.manifest):
            print(
                f"{result.document_id}@{result.revision}: {result.outcome}, фрагментов {result.fragments}, "
                f"страниц {result.pages}, без текста {result.empty_pages}, "
                f"прочитано запасным извлекателем {result.fallback_pages}"
            )
        if shutil.which("pdftotext") is None:
            print("pdftotext (poppler-utils) не найден: страницы, которые не прочитал pypdf, остались без текста")
    elif args.command == "search":
        statuses = ("approved", "under_review") if args.include_under_review else ("approved",)
        hits = search(store, args.model, args.query, args.limit, statuses=statuses)
        print(json.dumps([hit.to_dict() for hit in hits], ensure_ascii=False, indent=2))
    elif args.command == "activate":
        done = activate(store, args.manifest, args.document_id, args.revision, args.actor, args.reason)
        print(f"{done.document_id}: активна {done.current}, выведены {', '.join(done.previous) or 'нет'}")
    elif args.command == "preflight":
        problems = preflight(store, args.document_id, args.revision)
        print("Можно активировать" if not problems else "\n".join(problems))
        raise SystemExit(1 if problems else 0)
    elif args.command == "review":
        for row in store.review_queue():
            url = pdf_url(row["document_id"], row["revision"], row["pdf_page"])
            print(f"{row['evidence_id']}\t{url}\t{', '.join(json.loads(row['review_flags']))}\t{row['text']}")
    elif args.command == "verify":
        store.verify(args.evidence_id, args.actor, args.cell or args.text)
        print(f"{args.evidence_id}: сверено")
    elif args.command == "journal":
        print(json.dumps(journal(store, args.document_id), ensure_ascii=False, indent=2))
    elif args.command == "reindex":
        print(f"Проиндексировано фрагментов: {store.reindex()}")


if __name__ == "__main__":
    main()
