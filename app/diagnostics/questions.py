"""Ответ на вопрос механика по руководствам модели двигателя из текущего снимка.

Детерминированный ответ даётся, только если найденные фрагменты покрывают все
значимые слова вопроса. Иначе отказ: лучше передать вопрос мотористу, чем
ответить про соседнюю деталь. Уточнение нужно, если вопрос назван про другую
модель из базы или неподтверждённую редакцию, а также если для модели допустимы
несколько редакций одного руководства.
"""

import re
import sqlite3

from app.diagnostics.answers import (
    Composer,
    Draft,
    abstain,
    clarify,
    compose_verbatim,
    revision_conflict,
    to_evidence,
)
from app.diagnostics.models import Answer, ClaimKind, DiagnosticResult
from app.knowledge.registry import STATUSES, KnowledgeStore
from app.knowledge.search import Applicability, SearchHit, applicable_revisions, search
from app.knowledge.text import is_exact, terms

SEARCH_DEPTH = 5
# Фрагменты со счётом не хуже этой доли лучшего идут в ответ вместе с ним.
SCORE_BAND = 0.75
MAX_EVIDENCE = 3
# Основы слов вопроса, которые не несут предмета и не требуют опоры во фрагменте.
QUESTION_WORDS = {
    terms(word)[0]
    for word in ("подскажи", "скажи", "назови", "перечисли", "ставить", "норма", "норматив", "значение", "нужен")
}
KIND_RULES: list[tuple[ClaimKind, re.Pattern[str]]] = [
    ("cause", re.compile(r"причин", re.IGNORECASE)),
    ("risk", re.compile(r"риск|опасн|остановите", re.IGNORECASE)),
    ("check", re.compile(r"провер|измер|прослуш|сверь", re.IGNORECASE)),
    ("repair", re.compile(r"сним|установ|замен|затян|очист|подтяж", re.IGNORECASE)),
]
NOT_FOUND = (
    "В подтверждённых руководствах для модели {model} не нашлось ответа на этот вопрос. "
    "Посмотрите доступные материалы или передайте вопрос мотористу на дефектовку."
)


def claim_kind(hit: SearchHit) -> ClaimKind:
    """Строка таблицы и фрагмент с единицей измерения — норматив, его текст идёт дословно."""
    if hit.kind == "table_row":
        return "norm"
    ruled = next((kind for kind, pattern in KIND_RULES if pattern.search(hit.excerpt)), None)
    if ruled:
        return ruled
    return "norm" if any(term.startswith("zu") for term in terms(hit.excerpt)) else "check"


def covers(term: str, known: set[str]) -> bool:
    if is_exact(term) or len(term) < 5:
        return term in known
    return any(word.startswith(term[:-1]) for word in known)


def mentioned(name: str, question: str) -> bool:
    return re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w.-])", question, re.IGNORECASE) is not None


def other_models(store: KnowledgeStore, engine_model: str, question: str) -> tuple[list[str], list[str]]:
    """Модели из вопроса, кроме модели сессии: известные базе и похожие модификации той же серии без руководств."""
    with store.connect() as database:
        known = {row[0].casefold(): row[0] for row in database.execute("SELECT engine_model FROM document_models")}
    found = {model for model in known.values() if mentioned(model, question)}
    series = re.match(r"(.*[-. /])[^-. /]+$", engine_model)
    if series:
        pattern = rf"(?<![\w.-]){re.escape(series[1])}[\w.]*\w"
        matches = re.finditer(pattern, question, re.IGNORECASE)
        found.update(known.get(match[0].casefold(), match[0]) for match in matches)
    found = {model for model in found if model.casefold() != engine_model.casefold()}
    return sorted(found & set(known.values())), sorted(found - set(known.values()))


def unapproved_revisions(store: KnowledgeStore, applicability: Applicability, question: str) -> list[str]:
    """Редакции руководств модели, которые названы в вопросе, но не подтверждены."""
    if not re.search(r"редакц|издани|верси", question, re.IGNORECASE):
        return []
    every = applicable_revisions(store, applicability.engine_model, STATUSES).revisions
    return [
        f"{document_id}@{revision}"
        for document_id, revision in every
        if (document_id, revision) not in applicability.revisions and mentioned(revision, question)
    ]


def answer_question(
    store: KnowledgeStore, result: DiagnosticResult, question: str, compose: Composer = compose_verbatim
) -> Answer:
    model = result.engine_model
    not_found = NOT_FOUND.format(model=model)
    try:
        known, unknown_models = other_models(store, model, question)
        if known:
            return clarify(
                result.result_id,
                f"Вопрос про модель {', '.join(known)}, а в сессии двигатель {model}. "
                "Выберите машину с нужной моделью или уточните вопрос.",
            )
        if unknown_models:
            return abstain(
                result.result_id,
                f"Для модели {', '.join(unknown_models)} нет руководств в базе, а в сессии двигатель {model}. "
                "Передайте вопрос мотористу на дефектовку.",
            )
        applicability = applicable_revisions(store, model)
        revisions = unapproved_revisions(store, applicability, question)
        if revisions:
            return clarify(
                result.result_id,
                f"Редакция {', '.join(revisions)} не подтверждена для модели {model}. "
                "Уточните у моториста, можно ли ею пользоваться, или спросите без указания редакции.",
            )
        asked = [
            term
            for term in terms(re.sub(re.escape(model), " ", question, flags=re.IGNORECASE))
            if term not in QUESTION_WORDS
        ]
        if not asked:
            return clarify(result.result_id, "Уточните, о какой детали, узле или параметре вопрос.")
        if not applicability.revisions:
            return abstain(result.result_id, not_found)
        hits = search(store, model, question, SEARCH_DEPTH)
        if not hits:
            return abstain(result.result_id, not_found)
        chosen = [hit for hit in hits if hit.score <= hits[0].score * SCORE_BAND][:MAX_EVIDENCE] or hits[:1]
        conflict = revision_conflict(applicability, chosen)
        if conflict:
            return clarify(result.result_id, conflict)
        covered = {term for hit in chosen for term in terms(" ".join(filter(None, (hit.section, hit.excerpt))))}
        if not all(covers(term, covered) for term in asked):
            return abstain(result.result_id, not_found)
        evidence = to_evidence(store, [(claim_kind(hit), hit) for hit in chosen])
    except sqlite3.Error:
        return abstain(result.result_id, "База руководств недоступна. Передайте вопрос мотористу на дефектовку.")
    message = f"Ответ по руководству для модели {model}. Сверьте значения со страницей источника."
    return compose(Draft(result.result_id, message, [], evidence, question))
