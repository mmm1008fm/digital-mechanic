"""Сборка ответа из найденных доказательств. Общая для заключения и вопросов механика.

Решение `clarify` или `abstain` принимается до сборки. Композитор получает только
фрагменты применимых редакций и собирает из них `answer`. Детерминированный
композитор переносит текст фрагмента дословно. LLM-композитор (#40) заменит его
через тот же тип `Composer`.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from app.diagnostics.models import Answer, Citation, Claim, ClaimKind
from app.knowledge.registry import KnowledgeStore
from app.knowledge.search import Applicability, SearchHit


@dataclass(frozen=True)
class Evidence:
    kind: ClaimKind
    citation: Citation


@dataclass(frozen=True)
class Draft:
    result_id: str
    message: str
    observations: list[str]
    evidence: list[Evidence]
    question: str | None = None


Composer = Callable[[Draft], Answer]


def compose_verbatim(draft: Draft) -> Answer:
    """Наблюдение ML без ссылок, затем утверждения дословно по фрагментам."""
    claims = [Claim(kind="observation", text=text, citation_ids=[]) for text in draft.observations]
    claims += [
        Claim(kind=item.kind, text=item.citation.excerpt, citation_ids=[item.citation.citation_id])
        for item in draft.evidence
    ]
    citations = list({item.citation.citation_id: item.citation for item in draft.evidence}.values())
    return Answer(
        result_id=draft.result_id, disposition="answer", message=draft.message, claims=claims, citations=citations
    )


def abstain(result_id: str, message: str) -> Answer:
    return Answer(result_id=result_id, disposition="abstain", message=message, claims=[], citations=[])


def clarify(result_id: str, message: str) -> Answer:
    return Answer(result_id=result_id, disposition="clarify", message=message, claims=[], citations=[])


def revision_conflict(applicability: Applicability, hits: Iterable[SearchHit]) -> str | None:
    """Сообщение для `clarify`, если доказательство взято из документа с несколькими допустимыми редакциями."""
    conflicting = set(applicability.conflicting_documents).intersection(hit.document_id for hit in hits)
    if not conflicting:
        return None
    documents = "; ".join(
        f"{document_id} ({', '.join(revision for doc, revision in applicability.revisions if doc == document_id)})"
        for document_id in sorted(conflicting)
    )
    return (
        f"Для модели {applicability.engine_model} допустимы несколько редакций одного руководства: {documents}. "
        "Уточните у моториста действующую редакцию."
    )


def to_evidence(store: KnowledgeStore, picked: list[tuple[ClaimKind, SearchHit]]) -> list[Evidence]:
    """Цитаты контракта MVP из реестра. Повтор фрагмента в другом утверждении отбрасывается."""
    first: dict[str, tuple[ClaimKind, SearchHit]] = {}
    for kind, hit in picked:
        first.setdefault(hit.evidence_id, (kind, hit))
    unique = list(first.values())
    citations = store.citations([hit.evidence_id for _, hit in unique])
    return [
        Evidence(kind, Citation.model_validate(record)) for (kind, _), record in zip(unique, citations, strict=True)
    ]
