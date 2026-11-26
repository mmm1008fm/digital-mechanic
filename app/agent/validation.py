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
    pools = [{word.strip(EDGES) for word in words(excerpt)} for excerpt in excerpts]
    pairs = 0
    for index, word in enumerate(raw):
        value = word.strip(EDGES)
        if not any(char.isdigit() for char in value):
            continue
        needed = {value}
        ends_phrase = word.rstrip(")]»\"'")[-1:] in ".,;:!?"
        if NUMBER.fullmatch(value) and not ends_phrase and index + 1 < len(raw):
            unit = raw[index + 1].strip(EDGES)
            if unit and not NUMBER.fullmatch(unit):
                needed.add(unit)
        if not any(needed <= pool for pool in pools):
            return None
        pairs += len(needed) - 1
    return pairs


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
