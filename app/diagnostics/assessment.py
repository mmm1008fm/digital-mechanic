import re
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.diagnostics.answers import (
    Composer,
    Draft,
    Evidence,
    abstain,
    clarify,
    compose_verbatim,
    revision_conflict,
    to_evidence,
)
from app.diagnostics.compatibility import check_compatibility
from app.diagnostics.models import Answer, DiagnosticResult, NonBlank
from app.knowledge.registry import KnowledgeStore
from app.knowledge.search import SearchHit, applicable_revisions, search

# Заключение по пригодному отклонению. Вызывается только для `state=anomaly`.
Assessor = Callable[[DiagnosticResult], Answer]

CARDS_PATH = Path(__file__).with_name("cards.json")
SEARCH_DEPTH = 30
# Фрагмент длиннее страницы текста — сбой разбора PDF, в заключение он не идёт.
MAX_FRAGMENT = 4000
QUOTE_LENGTH = 600
# Отточие оглавления: «Сезонное обслуживание . . . . . 27».
CONTENTS_LINE = re.compile(r"(?:\.\s?){5,}")
HEADING_WORDS = 12
SENTENCE_MARKS = re.compile(r"[.,;:!?]|\d")
ACTION = re.compile(r"\w(?:ать|ять|ить|еть|уть|ыть)(?:ся)?\b", re.IGNORECASE)


def abstaining_assessor(result: DiagnosticResult) -> Answer:
    """Заключение без базы руководств: рекомендация остаётся неопределённой."""
    return abstain(result.result_id, "Источники для этого отклонения не подключены. Оцените двигатель вручную.")


class CardClaim(BaseModel):
    """Поисковый запрос и тип утверждения.

    `require` — подстроки, без которых фрагмент не подходит. С первой из них начинается
    цитата длинного фрагмента. `models` сужает запрос до перечисленных моделей двигателя.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["cause", "check", "risk", "repair", "norm"]
    query: NonBlank
    require: list[NonBlank] = []
    models: list[NonBlank] = []


class Card(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    title: NonBlank
    message: NonBlank
    claims: Annotated[list[CardClaim], Field(min_length=1)]


class CardSet(BaseModel):
    """Карточки по `anomaly_code`. Новый код добавляется данными, без правки логики."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cards: dict[NonBlank, Card]


def load_cards(path: Path = CARDS_PATH) -> CardSet:
    return CardSet.model_validate_json(path.read_text(encoding="utf-8"))


def flat(text: str) -> str:
    return " ".join(text.split()).lower().replace("ё", "е")


def without_content(text: str) -> bool:
    """Строка оглавления или заголовок без текста под ним: страницу называет, а что делать, не говорит.

    Оглавление узнаётся по отточию. Заголовок — короткая строка без знаков препинания, чисел и глагола действия.
    Такой фрагмент не идёт ни в заключение, ни в работы заявки, ни в рекомендацию вердикта.
    """
    body = " ".join(text.split()).strip("… ")
    if CONTENTS_LINE.search(body):
        return True
    return len(body.split()) <= HEADING_WORDS and not SENTENCE_MARKS.search(body) and not ACTION.search(body)


def pick(hits: list[SearchHit], require: list[str], used: set[str]) -> SearchHit | None:
    """Первый по рангу фрагмент со всеми обязательными подстроками, ещё не занятый другим утверждением.
    Оглавление и заголовок без текста пропускаются: вместо них берётся следующий фрагмент с содержанием."""
    parts = [flat(part) for part in require]
    for hit in hits:
        if hit.evidence_id in used or len(hit.excerpt) > MAX_FRAGMENT or without_content(hit.excerpt):
            continue
        text = flat(hit.excerpt)
        if all(part in text for part in parts):
            return hit
    return None


def quote(excerpt: str, require: list[str]) -> str:
    """Дословная вырезка не длиннее QUOTE_LENGTH. Длинный фрагмент начинается с первой обязательной подстроки."""
    text = " ".join(excerpt.split())
    if len(text) <= QUOTE_LENGTH:
        return text
    found = flat(text).find(flat(require[0])) if require else 0
    start = text.rfind(" ", 0, max(found, 0)) + 1
    end = len(text) if len(text) - start <= QUOTE_LENGTH else text.rfind(" ", start, start + QUOTE_LENGTH)
    end = end if end > start else start + QUOTE_LENGTH
    return f"{'… ' if start else ''}{text[start:end]}{' …' if end < len(text) else ''}"


def manual_assessor(
    store: KnowledgeStore, cards: CardSet | None = None, compose: Composer = compose_verbatim
) -> Assessor:
    """Заключение по карточке кода отклонения и фрагментам применимой редакции точной модели."""
    cards = cards or load_cards()

    def assess(result: DiagnosticResult) -> Answer:
        model = result.engine_model
        mismatch = check_compatibility(model, result.anomaly_code)
        if mismatch:
            return abstain(result.result_id, mismatch.reason)
        card = cards.cards.get(result.anomaly_code or "")
        if card is None:
            return abstain(
                result.result_id,
                f"Для кода {result.anomaly_code or 'без кода'} нет проверенной карточки причин и проверок. "
                "Оцените двигатель вручную по доступным материалам.",
            )
        try:
            applicability = applicable_revisions(store, model)
            if not applicability.revisions:
                return abstain(
                    result.result_id,
                    f"Для модели {model} нет подтверждённых руководств. Оцените двигатель вручную "
                    "или передайте запись мотористу на дефектовку.",
                )
            claims = [claim for claim in card.claims if not claim.models or model in claim.models]
            found = [search(store, model, claim.query, SEARCH_DEPTH) for claim in claims]
            conflict = revision_conflict(applicability, (hit for hits in found for hit in hits))
            if conflict:
                return clarify(result.result_id, conflict)
            picked: list[tuple[CardClaim, SearchHit]] = []
            for claim, hits in zip(claims, found, strict=True):
                if (hit := pick(hits, claim.require, {hit.evidence_id for _, hit in picked})) is not None:
                    picked.append((claim, hit))
            if not picked:
                return abstain(
                    result.result_id,
                    f"В руководствах на двигатель {model} нет раздела по отклонению «{card.title}». "
                    "Рекомендована дефектовка: передайте машину мотористу.",
                )
            evidence = [
                Evidence(item.kind, item.citation.model_copy(update={"excerpt": quote(hit.excerpt, claim.require)}))
                for item, (claim, hit) in zip(
                    to_evidence(store, [(claim.kind, hit) for claim, hit in picked]), picked, strict=True
                )
            ]
        except sqlite3.Error:
            return abstain(result.result_id, "База руководств недоступна. Оцените двигатель вручную.")
        return compose(Draft(result.result_id, card.message, result.observations, evidence))

    return assess
