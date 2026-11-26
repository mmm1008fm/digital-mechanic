"""Серверная проверка черновика модели перед выдачей механику.

В ответ попадает только утверждение, у которого каждая ссылка получена в этом же
запросе от инструмента, относится к утверждённой редакции руководства на двигатель
этой машины, а каждое число вместе с единицей дословно есть в цитируемом фрагменте.
Текст сообщения составляет сервер, а не модель.
"""

import re

from pydantic import BaseModel, ConfigDict

from app.agent.tools import NO_WORKORDERS, NOT_SENT, Session
from app.diagnostics.models import Answer, Citation, Claim, ClaimKind, DiagnosticResult
from app.diagnostics.presentation import MESSAGES, session_state
from app.knowledge.search import applicable_revisions

NUMBER = re.compile(r"\d+(?:[.,]\d+)?(?:–\d+(?:[.,]\d+)?)?")
EDGES = ".,;:!?()[]«»\"'"
BAD_RECORDING = ("retry_recording", "review_recording")
NO_CONCLUSIONS = " Выводы о двигателе по этой записи не делаются."


class DraftClaim(BaseModel):
    model_config = ConfigDict(extra="ignore")

    kind: ClaimKind
    text: str
    citation_ids: list[str] = []


class Draft(BaseModel):
    """Черновик ответа модели. Каждое утверждение — одна мысль со ссылками на evidence_id."""

    model_config = ConfigDict(extra="ignore")

    claims: list[DraftClaim] = []


def words(text: str) -> list[str]:
    return text.replace(" ", " ").replace(" ", " ").replace("-", "–").split()


def quoted_values(text: str, excerpts: list[str]) -> int | None:
    """Число пар «значение и единица», дословно найденных в одном фрагменте.
    `None`, если в тексте есть число или единица, которых во фрагментах нет."""
    raw = words(text)
    sources = [words(excerpt) for excerpt in excerpts]
    pairs = 0
    for index, word in enumerate(raw):
        value = word.strip(EDGES)
        if not any(char.isdigit() for char in value):
            continue
        unit = unit_after(raw, index)
        if not any(quotes(source, value, unit) for source in sources):
            return None
        pairs += unit is not None
    return pairs


def unit_after(raw: list[str], index: int) -> str | None:
    """Единица сразу после числа или `None`, если за числом конец фразы или другое число."""
    value = raw[index].strip(EDGES)
    if not NUMBER.fullmatch(value) or ends_phrase(raw[index]) or index + 1 == len(raw):
        return None
    unit = raw[index + 1].strip(EDGES)
    return unit if unit and not NUMBER.fullmatch(unit) else None


def ends_phrase(word: str) -> bool:
    return word.rstrip(")]»\"'")[-1:] in ".,;:!?"


def quotes(source: list[str], value: str, unit: str | None) -> bool:
    """Значение стоит во фрагменте с той же единицей. Если во фрагменте число без единицы рядом
    (ячейка таблицы «Момент: 190–210; Ед.: Н·м»), единица ищется во всём фрагменте."""
    places = [index for index, word in enumerate(source) if word.strip(EDGES) == value]
    if not places or unit is None:
        return bool(places)
    stripped = {word.strip(EDGES) for word in source}
    return any(
        unit_after(source, index) == unit or (unit_after(source, index) is None and unit in stripped)
        for index in places
    )


def applicable(session: Session) -> set[tuple[str, str]]:
    if session.knowledge is None:
        return set()
    return set(applicable_revisions(session.knowledge, session.result.engine_model).revisions)


def confirmed(draft: Draft, known: dict[str, Citation], revisions: set[tuple[str, str]]) -> list[Claim]:
    claims = []
    for claim in draft.claims:
        ids = list(dict.fromkeys(claim.citation_ids))
        if not claim.text.strip() or not ids or any(key not in known for key in ids):
            continue
        cited = [known[key] for key in ids]
        if any((source.document_id, source.document_revision) not in revisions for source in cited):
            continue
        pairs = quoted_values(claim.text, [source.excerpt for source in cited])
        if pairs is None or (claim.kind == "norm" and pairs == 0):
            continue
        claims.append(Claim(kind=claim.kind, text=claim.text.strip(), citation_ids=ids))
    return claims


def recording_reply(result: DiagnosticResult) -> Answer:
    return Answer(
        result_id=result.result_id,
        disposition="clarify",
        message=MESSAGES[session_state(result)],
        claims=[],
        citations=[],
    )


def checked_answer(session: Session, draft: Draft) -> Answer:
    result = session.result
    state = session_state(result)
    known = dict(session.found)
    claims: list[Claim] = []
    assessment = session.view.assessment if session.view is not None else None
    if session.view is not None and state not in BAD_RECORDING:
        claims += [
            Claim(kind="observation", text=text, citation_ids=[])
            for text in (session.view.message, *session.view.diagnostic.observations)
        ]
    if assessment is not None:
        known.update({citation.citation_id: citation for citation in assessment.citations})
        claims += assessment.claims
    checked = confirmed(draft, known, applicable(session))
    if state in BAD_RECORDING:
        checked = [claim for claim in checked if claim.kind == "norm"]
    claims += [claim for claim in checked if claim not in claims]

    if state in BAD_RECORDING:
        message = MESSAGES[state] + (NO_CONCLUSIONS if claims else "")
    elif session.preview is not None:
        message = f"Предпросмотр заявки на дефектовку готов. {NOT_SENT}"
    elif any(tool.detail == NO_WORKORDERS for tool in session.tools):
        message = NO_WORKORDERS
    elif checked:
        message = f"Ответ по руководству на двигатель {result.engine_model}. Каждое утверждение сверено с источником."
    elif claims:
        message = session.view.message
    else:
        message = (
            f"В руководствах на двигатель {result.engine_model} подтверждённого ответа нет. "
            "Рекомендую дефектовку."
        )
    answered = bool(claims) or (session.preview is not None and state not in BAD_RECORDING)
    if not answered and state in BAD_RECORDING:
        return recording_reply(result)
    used = {key for claim in claims for key in claim.citation_ids}
    return Answer(
        result_id=result.result_id,
        disposition="answer" if answered else "abstain",
        message=message,
        claims=claims if answered else [],
        citations=[known[key] for key in known if key in used] if answered else [],
    )
