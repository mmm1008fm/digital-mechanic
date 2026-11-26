"""Подсказки вопросов для механика: что можно спросить по руководству этой машины.

Подсказка — готовый вопрос, на который в подтверждённом руководстве точной
модели есть что показать. Источники по порядку:

1. примеры вопросов из карточек проверенных фактов (`examples` в файле карточек);
2. названия таблиц на страницах рядом с уже показанными цитатами (заключение
   сослалось на страницу 4 — таблица зазоров на странице 5 скорее всего нужна);
3. названия остальных таблиц руководства.

Подсказка не выдаётся, если поиск по ней ничего не находит: несверенный текст
скана и чужая модель в подсказки не попадают, потому что их нет в поиске.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from app.knowledge.registry import KnowledgeStore
from app.knowledge.search import applicable_revisions, search

TABLE_NUMBER = re.compile(r"^Таблица\s+[0-9]+(?:\.[0-9]+)?\.?\s*", re.IGNORECASE)
NEAR_PAGES = 2
DEFAULT_LIMIT = 5


def _card_examples(cards_path: Path | None, engine_model: str, approved: set[tuple[str, str]]) -> list[str]:
    if cards_path is None or not cards_path.exists():
        return []
    try:
        data = json.loads(cards_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if data.get("engine_model") != engine_model or (data.get("document_id"), data.get("revision")) not in approved:
        return []
    return [text for text in data.get("examples", []) if isinstance(text, str) and text.strip()]


def _table_titles(store: KnowledgeStore, pairs: list[tuple[str, str]], near: dict[tuple[str, str], set[int]]) -> list[str]:
    close: list[tuple[int, int, str]] = []
    rest: list[str] = []
    for document_id, revision in pairs:
        pages = near.get((document_id, revision), set())
        for row in store.fragments(document_id, revision):
            if row["kind"] != "table_row" or not row["verified"] or not row["table_caption"]:
                continue
            title = TABLE_NUMBER.sub("", row["table_caption"]).strip(" .")
            if len(title) < 8:
                continue
            spots = (row["continued_from_page"] or row["pdf_page"], row["pdf_page"])
            distance = min((abs(page - spot) for page in pages for spot in spots), default=None)
            if distance is not None and distance <= NEAR_PAGES:
                close.append((distance, len(close), title))
            else:
                rest.append(title)
    # Ближайшая к цитате таблица первой, при равном расстоянии — в порядке руководства.
    return [*(title for _, _, title in sorted(close)), *rest]


def suggestions(
    store: KnowledgeStore,
    engine_model: str,
    near_evidence: list[str] | None = None,
    cards_path: Path | None = None,
    limit: int = DEFAULT_LIMIT,
) -> list[str]:
    pairs = applicable_revisions(store, engine_model).revisions
    if not pairs:
        return []
    approved = set(pairs)
    near: dict[tuple[str, str], set[int]] = {}
    for row in store.evidence(list(near_evidence or [])).values():
        key = (row["document_id"], row["revision"])
        if key in approved:
            near.setdefault(key, set()).add(row["pdf_page"])
    result: list[str] = []
    seen: set[str] = set()
    for text in [*_card_examples(cards_path, engine_model, approved), *_table_titles(store, pairs, near)]:
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        if search(store, engine_model, text, limit=1):
            result.append(text)
        if len(result) >= limit:
            break
    return result
