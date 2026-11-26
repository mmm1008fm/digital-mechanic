"""Стабильные идентификаторы доказательств и комплекты подтверждений.

`evidence_id` зависит от документа, редакции, физической страницы и
нормализованного содержания фрагмента, а не от его порядкового номера.
Повторный импорт той же редакции и изменение разбора соседних абзацев не
меняют идентификатор. Другая редакция всегда даёт другой идентификатор.

Комплект подтверждения — набор `evidence_id`, которые нужны одновременно.
Вопрос может иметь несколько альтернативных комплектов. Ответ подтверждён,
если цитаты покрывают хотя бы один комплект целиком.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

EvidenceSet = Sequence[str]


def _canonical(text: str) -> str:
    return " ".join(text.replace("ё", "е").replace("Ё", "Е").split()).casefold()


def stable_evidence_id(
    document_id: str,
    revision: str,
    pdf_page: int,
    kind: str,
    content: str,
    occurrence: int = 1,
) -> str:
    """`документ@редакция:pN:хеш`. `occurrence` различает одинаковые фрагменты на одной странице."""
    payload = "\x1f".join([document_id, revision, str(pdf_page), kind, _canonical(content), str(occurrence)])
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:10]
    return f"{document_id}@{revision}:p{pdf_page}:{digest}"


def missing_from(cited: Iterable[str], evidence_set: EvidenceSet) -> list[str]:
    have = set(cited)
    return [evidence_id for evidence_id in evidence_set if evidence_id not in have]


def is_supported(cited: Iterable[str], evidence_sets: Sequence[EvidenceSet]) -> bool:
    """Цитаты покрывают хотя бы один альтернативный комплект целиком."""
    cited = list(cited)
    return any(evidence_set and not missing_from(cited, evidence_set) for evidence_set in evidence_sets)


@dataclass(frozen=True)
class EvidenceRecall:
    any_at_k: bool
    complete_at_k: bool


def recall_at_k(ranked: Sequence[str], evidence_sets: Sequence[EvidenceSet], k: int = 5) -> EvidenceRecall:
    """AnyEvidence@k: в первых k есть хоть один нужный фрагмент.
    CompleteEvidence@k: в первых k есть полный комплект."""
    head = list(ranked[:k])
    needed = {evidence_id for evidence_set in evidence_sets for evidence_id in evidence_set}
    return EvidenceRecall(
        any_at_k=bool(needed.intersection(head)),
        complete_at_k=is_supported(head, evidence_sets),
    )


def citation(row: sqlite3.Row) -> dict:
    """Запись цитаты по контракту MVP из строки таблицы `fragments`."""
    return {
        "citation_id": row["evidence_id"],
        "document_id": row["document_id"],
        "document_revision": row["revision"],
        "pdf_page": row["pdf_page"],
        "printed_page": row["printed_page"],
        "excerpt": row["search_text"],
    }
