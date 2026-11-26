import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.diagnostics.answers import (
    Composer,
    Draft,
    abstain,
    clarify,
    compose_verbatim,
    revision_conflict,
    to_evidence,
)
from app.diagnostics.models import Answer, DiagnosticResult, NonBlank
from app.knowledge.registry import KnowledgeStore
from app.knowledge.search import SearchHit, applicable_revisions, search

# Заключение по пригодному отклонению. Вызывается только для `state=anomaly`.
Assessor = Callable[[DiagnosticResult], Answer]

CARDS_PATH = Path(__file__).with_name("cards.json")
SEARCH_DEPTH = 5


def abstaining_assessor(result: DiagnosticResult) -> Answer:
    """Заключение без базы руководств: рекомендация остаётся неопределённой."""
    return abstain(result.result_id, "Источники для этого отклонения не подключены. Оцените двигатель вручную.")


class CardClaim(BaseModel):
    """Поисковый запрос и тип утверждения. `require` — подстроки, без которых фрагмент не подходит."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["cause", "check", "risk", "repair", "norm"]
    query: NonBlank
    require: list[NonBlank] = []


class Card(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    message: NonBlank
    claims: Annotated[list[CardClaim], Field(min_length=1)]


class CardSet(BaseModel):
    """Карточки по `anomaly_code`. Новый код добавляется данными, без правки логики."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cards: dict[NonBlank, Card]


def load_cards(path: Path = CARDS_PATH) -> CardSet:
    return CardSet.model_validate_json(path.read_text(encoding="utf-8"))


def pick(hits: list[SearchHit], require: list[str]) -> SearchHit | None:
    return next((hit for hit in hits if all(part.casefold() in hit.excerpt.casefold() for part in require)), None)


def manual_assessor(
    store: KnowledgeStore, cards: CardSet | None = None, compose: Composer = compose_verbatim
) -> Assessor:
    """Заключение по карточке кода отклонения и фрагментам применимой редакции точной модели."""
    cards = cards or load_cards()

    def assess(result: DiagnosticResult) -> Answer:
        model = result.engine_model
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
            found = [search(store, model, claim.query, SEARCH_DEPTH) for claim in card.claims]
            conflict = revision_conflict(applicability, (hit for hits in found for hit in hits))
            if conflict:
                return clarify(result.result_id, conflict)
            picked = [
                (claim.kind, hit)
                for claim, hits in zip(card.claims, found, strict=True)
                if (hit := pick(hits, claim.require)) is not None
            ]
            if not picked:
                return abstain(
                    result.result_id,
                    f"В руководствах модели {model} не нашлось фрагментов по этому отклонению. "
                    "Оцените двигатель вручную.",
                )
            evidence = to_evidence(store, picked)
        except sqlite3.Error:
            return abstain(result.result_id, "База руководств недоступна. Оцените двигатель вручную.")
        return compose(Draft(result.result_id, card.message, result.observations, evidence))

    return assess
