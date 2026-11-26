"""Командная строка базы руководств.

    uv run python -m app.knowledge.cli import app/knowledge/demo/manifest.json
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from app.knowledge.registry import KnowledgeStore

DEFAULT_DB = Path(os.environ.get("DIGITAL_MECHANIC_KNOWLEDGE_DB", "data/knowledge.sqlite3"))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="app.knowledge.cli", description="База руководств")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import", help="Импортировать документы из manifest.json")
    importer.add_argument("manifest", type=Path)
    args = parser.parse_args(argv)

    store = KnowledgeStore(args.db)
    store.initialize()
    if args.command == "import":
        for result in store.import_manifest(args.manifest):
            print(f"{result.document_id}@{result.revision}: {result.outcome}, фрагментов {result.fragments}")


if __name__ == "__main__":
    main()
