"""Базовый поиск B0: фильтр применимости, затем BM25 по SQLite FTS5.

Кандидаты сначала ограничиваются точной моделью двигателя и допустимыми
редакциями. Ранжируются только они, поэтому фрагмент соседней модификации
или спорной редакции не попадает в выдачу ни на каком месте.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass

from app.knowledge.registry import KnowledgeStore, code_term
from app.knowledge.text import find_codes, query_terms

DEFAULT_STATUSES = ("approved",)
# Вес столбцов bm25(): evidence_id не индексируется, terms, codes.
BM25_WEIGHTS = (0.0, 1.0, 4.0)


@dataclass(frozen=True)
class SearchHit:
    rank: int
    evidence_id: str
    engine_model: str
    document_id: str
    revision: str
    pdf_page: int
    printed_page: str | None
    kind: str
    section: str | None
    table_caption: str | None
    excerpt: str
    score: float

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Applicability:
    engine_model: str
    revisions: list[tuple[str, str]]

    @property
    def conflicting_documents(self) -> list[str]:
        """Документы, у которых для модели допустимы несколько редакций сразу."""
        seen: dict[str, int] = {}
        for document_id, _ in self.revisions:
            seen[document_id] = seen.get(document_id, 0) + 1
        return sorted(document_id for document_id, count in seen.items() if count > 1)


def applicable_revisions(
    store: KnowledgeStore,
    engine_model: str,
    statuses: Iterable[str] = DEFAULT_STATUSES,
    revisions: Iterable[tuple[str, str]] | None = None,
) -> Applicability:
    statuses = tuple(statuses)
    allowed = set(revisions) if revisions is not None else None
    with store.connect() as database:
        rows = database.execute(
            f"""
            SELECT d.document_id, d.revision FROM documents d
            JOIN document_models m ON m.document_id = d.document_id AND m.revision = d.revision
            WHERE m.engine_model = ? AND d.status IN ({",".join("?" * len(statuses))})
            ORDER BY d.document_id, d.revision
            """,
            (engine_model, *statuses),
        ).fetchall()
    found = [(row["document_id"], row["revision"]) for row in rows]
    if allowed is not None:
        found = [pair for pair in found if pair in allowed]
    return Applicability(engine_model, found)


def build_match(query: str) -> str | None:
    words = query_terms(query)
    codes = [f'codes:"{code_term(code)}"' for code in find_codes(query)]
    if not words and not codes:
        return None
    text = f"terms:({' OR '.join(words)})" if words else ""
    # Код детали в вопросе обязателен: похожий код не подменяет точный.
    return " AND ".join(part for part in [*codes, text] if part) if codes else text


def search(
    store: KnowledgeStore,
    engine_model: str,
    query: str,
    limit: int = 5,
    statuses: Iterable[str] = DEFAULT_STATUSES,
    revisions: Iterable[tuple[str, str]] | None = None,
    include_unverified: bool = False,
) -> list[SearchHit]:
    applicability = applicable_revisions(store, engine_model, statuses, revisions)
    match = build_match(query)
    if match is None or not applicability.revisions:
        return []
    pairs = applicability.revisions
    pair_filter = " OR ".join("(f.document_id = ? AND f.revision = ?)" for _ in pairs)
    with store.connect() as database:
        rows = database.execute(
            f"""
            WITH candidates AS (
                SELECT f.rowid AS rowid, f.* FROM fragments f
                WHERE f.kind NOT IN ('heading', 'toc') AND (f.verified = 1 OR ?) AND ({pair_filter})
            )
            SELECT c.*, bm25(fragment_index, ?, ?, ?) AS score
            FROM fragment_index
            JOIN candidates c ON c.evidence_id = fragment_index.evidence_id
            WHERE fragment_index MATCH ?
            ORDER BY score, c.document_id, c.revision, c.pdf_page, c.ordinal
            LIMIT ?
            """,
            (int(include_unverified), *[value for pair in pairs for value in pair], *BM25_WEIGHTS, match, limit),
        ).fetchall()
    return [
        SearchHit(
            rank=rank,
            evidence_id=row["evidence_id"],
            engine_model=engine_model,
            document_id=row["document_id"],
            revision=row["revision"],
            pdf_page=row["pdf_page"],
            printed_page=row["printed_page"],
            kind=row["kind"],
            section=row["section"],
            table_caption=row["table_caption"],
            excerpt=row["search_text"],
            score=round(row["score"], 4),
        )
        for rank, row in enumerate(rows, start=1)
    ]
