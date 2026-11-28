"""Серверная проверка черновика модели перед выдачей механику.

В ответ попадает только утверждение, которое дословно и непрерывно процитировано из
фрагмента, полученного в этом же запросе от инструмента. Фрагмент относится к
утверждённой редакции руководства на двигатель этой машины. Своих слов модели в
ответе нет, поэтому число, единица и условие приходят из руководства без изменений.
Наблюдения диагностики и истории, а также сравнение замера с допуском добавляет сервер.
"""

import re

from pydantic import BaseModel, ConfigDict

from app.agent.tools import NOT_SENT, Session, confirmed_text
from app.diagnostics.fleet import GROUPS
from app.diagnostics.models import Answer, Citation, Claim, ClaimKind, DiagnosticResult
from app.diagnostics.presentation import MESSAGES, session_state, state_message
from app.knowledge.search import applicable_revisions

EDGES = " .,;:!?()[]«»\"'…"
MIN_QUOTE_WORDS = 3
# Цитата сразу после отрицания меняет смысл: «не допускается» превращается в «допускается».
NEGATIONS = {"не", "ни", "нет", "без", "нельзя", "запрещается", "запрещено", "никогда"}
BAD_RECORDING = ("retry_recording", "review_recording")
NO_CONCLUSIONS = " Выводы о двигателе по этой записи не делаются."


class DraftClaim(BaseModel):
    model_config = ConfigDict(extra="ignore")

    kind: ClaimKind
    text: str
    citation_ids: list[str] = []


class Draft(BaseModel):
    """Черновик ответа модели. Каждое утверждение — цитата фрагмента со ссылкой на его evidence_id."""

    model_config = ConfigDict(extra="ignore")

    claims: list[DraftClaim] = []


def squeeze(text: str) -> str:
    text = " ".join(text.replace("ё", "е").replace("Ё", "Е").replace("-", "–").split()).casefold()
    # Перенос слова в PDF («ко- ленчатого»): модель цитирует слово целиком, сравнение идёт без переноса.
    return re.sub(r"(?<=[^\W\d_])– (?=[^\W\d_])", "", text)


def quoted(text: str, excerpt: str) -> bool:
    """Текст — непрерывная цитата фрагмента от границы слова до границы слова.
    Регистр, пробелы и знаки по краям не учитываются."""
    quote = squeeze(text).strip(EDGES)
    if len(quote.split()) < MIN_QUOTE_WORDS:
        return False
    source = squeeze(excerpt)
    for match in re.finditer(rf"(?<!\w){re.escape(quote)}(?!\w)", source):
        before = source[: match.start()].rsplit(None, 1)[-1:]
        if not before or before[0].strip(EDGES) not in NEGATIONS:
            return True
    return False


def applicable(session: Session) -> set[tuple[str, str]]:
    return set(applicable_revisions(session.knowledge, session.result.engine_model).revisions)


def confirmed(draft: Draft, known: dict[str, Citation], revisions: set[tuple[str, str]]) -> list[Claim]:
    claims = []
    for claim in draft.claims:
        ids = list(dict.fromkeys(claim.citation_ids))
        if claim.kind == "observation" or not ids or any(key not in known for key in ids):
            continue
        if any((known[key].document_id, known[key].document_revision) not in revisions for key in ids):
            continue
        sources = [key for key in ids if quoted(claim.text, known[key].excerpt)]
        if not sources or (claim.kind == "norm" and not any(char.isdigit() for char in claim.text)):
            continue
        claims.append(Claim(kind=claim.kind, text=claim.text.strip(), citation_ids=sources))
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
    bad = state in BAD_RECORDING
    if bad and session.history_view is not None:
        return recording_reply(result)
    known = dict(session.found)
    claims: list[Claim] = []
    if session.view is not None and not bad:
        claims += [
            Claim(kind="observation", text=text, citation_ids=[])
            for text in (state_message(session.view.diagnostic), *session.view.diagnostic.observations)
        ]
        if session.view.assessment is not None:
            known.update({citation.citation_id: citation for citation in session.view.assessment.citations})
            claims += session.view.assessment.claims
    if session.history_view is not None:
        claims.append(Claim(kind="observation", text=session.history_view.memory.summary, citation_ids=[]))
        if session.history_view.requests:
            numbers = ", ".join(request.request_id for request in session.history_view.requests[-5:])
            claims.append(Claim(kind="observation", text=f"Последние подтверждённые заявки: {numbers}.", citation_ids=[]))
        if session.fleet_item is not None:
            item = session.fleet_item
            status = f"Статус в парке — {GROUPS[item.group]}. {item.reason}"
            claims.append(Claim(kind="observation", text=status, citation_ids=[]))
    measurement = session.measurement_answer if not bad else None
    if measurement is not None and measurement.disposition == "answer":
        known.update({citation.citation_id: citation for citation in measurement.citations})
        claims.extend(measurement.claims)
    checked = confirmed(draft, known, applicable(session)) if draft.claims else []
    if bad:
        checked = [claim for claim in checked if claim.kind == "norm"]
    claims = list({(claim.kind, claim.text): claim for claim in (*claims, *checked)}.values())

    if bad:
        if not claims:
            return recording_reply(result)
        message = MESSAGES[state] + NO_CONCLUSIONS
    elif session.preview is not None:
        message = (
            f"Предпросмотр заявки на дефектовку готов, ревизия {session.preview.preview_revision}. "
            f"{NOT_SENT} Проверьте черновик и подтвердите заявку кнопкой."
        )
    elif session.confirmed_request_id is not None:
        message = session.confirmed_message or confirmed_text(session.confirmed_request_id, None, None)
    elif session.refusal is not None:
        message = session.refusal
    elif measurement is not None:
        if not claims:
            return measurement
        message = measurement.message
    elif checked:
        message = f"Ответ по руководству на двигатель {result.engine_model}. Утверждения — дословные цитаты источника."
    elif session.view is not None:
        message = state_message(session.view.diagnostic)
    elif session.history_view is not None:
        message = session.history_view.memory.summary
    else:
        message = (
            f"В руководствах на двигатель {result.engine_model} подтверждённого ответа нет. "
            "Рекомендую дефектовку."
        )
    answered = bool(claims) or session.preview is not None or session.confirmed_request_id is not None
    used = {key for claim in claims for key in claim.citation_ids}
    return Answer(
        result_id=result.result_id,
        disposition="answer" if answered else "abstain",
        message=message,
        claims=claims,
        citations=[known[key] for key in known if key in used],
    )
