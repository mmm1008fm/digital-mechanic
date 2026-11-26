"""Командная строка базы руководств.

    uv run python -m app.knowledge.cli import app/knowledge/demo/manifest.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path

from app.knowledge.registry import KnowledgeStore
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
    elif args.command == "reindex":
        print(f"Проиндексировано фрагментов: {store.reindex()}")


if __name__ == "__main__":
    main()
