"""Учебный прогон B0: сохраняет ранжированные evidence_id по пробным вопросам.

    uv run python -m app.knowledge.demo.b0_probe

Результат пишется в `b0-probe.json` рядом со скриптом. Вопросы проверяют
близкий код, русские словоформы, единицы измерения и фильтр применимости.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app.knowledge.registry import KnowledgeStore
from app.knowledge.search import search

HERE = Path(__file__).resolve().parent

PROBES = [
    {"id": "form-1", "aspect": "словоформа", "model": "УЧ-ДВС-А", "query": "Какой зазор впускного клапана?"},
    {"id": "form-2", "aspect": "словоформа", "model": "УЧ-ДВС-А", "query": "затяжку болтов головки"},
    {"id": "unit-1", "aspect": "единица", "model": "УЧ-ДВС-А", "query": "окончательный момент в ньютон-метрах"},
    {"id": "unit-2", "aspect": "единица", "model": "УЧ-ДВС-А", "query": "давление масла в кгс/см2"},
    {"id": "unit-3", "aspect": "единица", "model": "УЧ-ДВС-А", "query": "зазор клапана в миллиметрах"},
    {"id": "code-1", "aspect": "близкий код", "model": "УЧ-ДВС-А", "query": "прокладка 4090.1003020"},
    {"id": "code-2", "aspect": "близкий код", "model": "УЧ-ДВС-А", "query": "прокладка 4091.1003020"},
    {"id": "model-1", "aspect": "соседняя модификация", "model": "УЧ-ДВС-Б", "query": "окончательная затяжка болтов головки"},
    {"id": "model-2", "aspect": "неизвестная модель", "model": "УЧ-ДВС-В", "query": "окончательная затяжка болтов головки"},
    {"id": "signal-1", "aspect": "сигнал ML", "model": "УЧ-ДВС-А", "query": "причины стука DEMO_UNCLASSIFIED_SOUND"},
]


def run(store: KnowledgeStore, limit: int = 5) -> list[dict]:
    results = []
    for probe in PROBES:
        hits = search(store, probe["model"], probe["query"], limit)
        results.append(
            {
                **probe,
                "ranked": [
                    {"evidence_id": hit.evidence_id, "pdf_page": hit.pdf_page, "printed_page": hit.printed_page,
                     "score": hit.score, "excerpt": hit.excerpt[:120]}
                    for hit in hits
                ],
            }
        )
    return results


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        store = KnowledgeStore(Path(directory) / "knowledge.sqlite3")
        store.initialize()
        store.import_manifest(HERE / "manifest.json")
        report = {
            "fixture_scope": "Учебный прогон на синтетическом корпусе.",
            "search": "B0: фильтр модели и редакции, затем BM25 FTS5",
            "probes": run(store),
        }
    out = HERE / "b0-probe.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(out.name)


if __name__ == "__main__":
    main()
