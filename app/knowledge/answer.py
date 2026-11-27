"""Детерминированный ответ по карточкам проверенных фактов (B1).

`answer(store, cards, engine_model, question)` возвращает объект ответа по
контракту MVP: `disposition` (`answer`, `clarify`, `abstain`), `message`,
`claims[]` с `citation_ids` и `citations[]`. Языковая модель не нужна.

Порядок решений:
1. Нет модели — уточнение. Для модели нет подтверждённого руководства — отказ.
2. Вопрос про другую модель или неподтверждённую редакцию — уточнение.
3. Подходящая карточка с подходящим условием — ответ с её источниками.
   Семейство без различителя (например, «зазор» без «впуск/выпуск») — уточнение
   или все карточки семейства, как задано в файле карточек.
4. Условие вопроса вне условия норматива (обороты, прогретый двигатель) — отказ.
5. Карточки нет — отказ с перечнем мест, которые нашёл B0, без утверждений.

Карточка загружается, только если её значение, единица и условие дословно
есть в тексте её доказательств. Иначе загрузка падает: непроверенное число
не попадает в нормативный ответ.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from app.knowledge.registry import STATUSES, KnowledgeStore, RegistryError
from app.knowledge.search import applicable_revisions, search
from app.knowledge.text import find_codes, normalize_units, terms

# Код модели и обозначение редакции заканчиваются буквой или цифрой: точка в конце предложения в них не входит.
ENGINE_CODE = re.compile(r"\b(?:УЧ-ДВС-[А-ЯA-Z]+|ЯМЗ-[0-9](?:[\w.]*\w)?|ЗМЗ-[0-9](?:[\w.]*\w)?)", re.IGNORECASE)
REVISION_MENTION = re.compile(r"редакци[яиюей]\s+([\w.-]*\w)", re.IGNORECASE)


def _has_value(text: str, value: str) -> bool:
    """Значение норматива стоит в тексте отдельно, а не внутри другого числа."""
    return re.search(rf"(?<![0-9,.]){re.escape(value)}(?![0-9])", text) is not None


class CardError(RegistryError):
    pass


@dataclass
class Card:
    card_id: str
    kind: str
    text: str
    evidence_ids: list[str]
    keys: list[list[str]] = field(default_factory=list)
    codes: list[str] = field(default_factory=list)
    family: str | None = None
    discriminator: list[str] = field(default_factory=list)
    norm: dict | None = None
    excludes: list[dict] = field(default_factory=list)


@dataclass
class CardSet:
    engine_model: str
    document_id: str
    revision: str
    families: dict[str, dict]
    cards: list[Card]
    verified_by: str | None


def _matches(stems: list[str], key: str) -> bool:
    key = key.casefold()
    return any(stem.startswith(key) or (len(stem) >= 4 and key.startswith(stem)) for stem in stems)


def _groups_hit(stems: list[str], groups: list[list[str]]) -> bool:
    return bool(groups) and all(any(_matches(stems, key) for key in group) for group in groups)


def load_cards(store: KnowledgeStore, path: Path) -> CardSet:
    data = json.loads(path.read_text(encoding="utf-8"))
    document_id, revision = data["document_id"], data["revision"]
    record = store.document(document_id, revision)
    if record is None:
        raise CardError(f"Карточки ссылаются на незарегистрированную редакцию {document_id}@{revision}")
    if record.meta.status != "approved" or data["engine_model"] not in record.meta.engine_models:
        raise CardError("Карточки допустимы только для подтверждённой редакции своей модели")
    rows = store.fragments(document_id, revision)
    cards = []
    for raw in data["cards"]:
        evidence_ids, texts = [], []
        for locator in raw["evidence"]:
            found = [
                row for row in rows
                if row["pdf_page"] == locator["pdf_page"] and row["text"].startswith(locator["starts_with"])
            ]
            if len(found) != 1:
                raise CardError(f"{raw['card_id']}: место {locator} найдено {len(found)} раз")
            if not found[0]["verified"]:
                raise CardError(f"{raw['card_id']}: место {locator} не сверено после OCR")
            evidence_ids.append(found[0]["evidence_id"])
            texts.append(normalize_units(found[0]["search_text"]))
        norm = raw.get("norm")
        if norm:
            joined = " ".join(texts)
            # Условие может состоять из частей через «;»: каждая должна быть в источнике дословно.
            needles = [norm["unit"], *norm["condition"].split(";")]
            for needle in needles:
                if normalize_units(needle.strip()) not in joined:
                    raise CardError(f"{raw['card_id']}: «{needle.strip()}» не найдено в источнике")
            value = normalize_units(norm["value"].strip())
            if not _has_value(joined, value):
                raise CardError(f"{raw['card_id']}: значение «{norm['value']}» не найдено в источнике")
            # Механик читает текст карточки: число в нём должно быть тем же, что сверено с источником.
            if not _has_value(normalize_units(raw["text"]), value):
                raise CardError(f"{raw['card_id']}: в тексте карточки нет значения «{norm['value']}»")
        cards.append(Card(
            card_id=raw["card_id"], kind=raw["kind"], text=raw["text"], evidence_ids=evidence_ids,
            keys=raw.get("keys", []), codes=raw.get("codes", []), family=raw.get("family"),
            discriminator=raw.get("discriminator", []), norm=norm, excludes=raw.get("excludes", []),
        ))
    return CardSet(data["engine_model"], document_id, revision, data.get("families", {}), cards, data.get("verified_by"))


def _response(disposition: str, message: str, claims=None, citations=None, **extra) -> dict:
    return {"disposition": disposition, "message": message, "claims": claims or [], "citations": citations or [], **extra}


def _known_models(store: KnowledgeStore) -> set[str]:
    with store.connect() as database:
        return {row[0] for row in database.execute("SELECT DISTINCT engine_model FROM document_models")}


def answer(store: KnowledgeStore, card_sets: list[CardSet], engine_model: str | None, question: str) -> dict:
    if not engine_model:
        return _response("clarify", "Модель двигателя неизвестна. Выберите машину, чтобы найти её руководство.",
                         clarify_needed=["точная модель двигателя"])
    mentioned = {match.group(0).upper() for match in ENGINE_CODE.finditer(question)}
    others = sorted(mentioned - {engine_model.upper()})
    if others:
        return _response("clarify", f"Выбрана машина с {engine_model}, а вопрос про {', '.join(others)}. "
                         "Выберите машину с этой моделью, чтобы ответить по её руководству.",
                         clarify_needed=["машина с нужной моделью двигателя"])
    applicability = applicable_revisions(store, engine_model)
    if not applicability.revisions:
        return _response("abstain", f"Для модели {engine_model} нет подтверждённого руководства. "
                         "Передайте вопрос мотористу.")
    if applicability.conflicting_documents:
        return _response("clarify", "Для этой модели подтверждены несколько редакций одного руководства. "
                         "Уточните редакцию экземпляра.", clarify_needed=["редакция руководства"])
    approved_pairs = set(applicability.revisions)
    approved = {revision for _, revision in approved_pairs}
    known = {revision for _, revision in applicable_revisions(store, engine_model, STATUSES).revisions}
    for match in REVISION_MENTION.finditer(question):
        # «Редакция руководства» без обозначения — не ссылка на редакцию.
        named = match.group(1) in known or any(char.isdigit() for char in match.group(1))
        if named and match.group(1) not in approved:
            return _response("clarify", f"Редакция {match.group(1)} не подтверждена для {engine_model}. "
                             "Числа из неё не выдаются как норматив. Ответить по подтверждённой редакции?",
                             clarify_needed=["подтверждение редакции мотористом"])

    stems = terms(question)
    codes = set(find_codes(question))
    candidates: list[tuple[int, int, Card]] = []  # (сила совпадения, приоритет, карточка)
    family_hits: dict[str, CardSet] = {}
    for card_set in card_sets:
        # Сверяется пара документ и редакция: выведенный документ не должен отвечать
        # только потому, что у другого руководства модели редакция названа так же.
        if card_set.engine_model != engine_model or (card_set.document_id, card_set.revision) not in approved_pairs:
            continue
        for name, family in card_set.families.items():
            if _groups_hit(stems, family["keys"]):
                family_hits[name] = card_set
        for card in card_set.cards:
            if card.codes and codes & set(card.codes):
                candidates.append((10, 1, card))
            elif card.family and card.family in family_hits:
                if any(_matches(stems, key) for key in card.discriminator):
                    candidates.append((len(card_set.families[card.family]["keys"]) + 1, 1, card))
            elif card.keys and _groups_hit(stems, card.keys):
                candidates.append((len(card.keys), 1, card))
    discriminated = {card.family for _, _, card in candidates if card.family}
    for name, card_set in family_hits.items():
        if name in discriminated:
            continue
        family = card_set.families[name]
        strength = len(family["keys"])
        if family["missing_discriminator"] == "all":
            candidates += [(strength, 1, card) for card in card_set.cards if card.family == name]
        else:
            candidates.append((strength, 0, Card(f"family:{name}", "clarify", family["clarify_message"], [],
                                                 discriminator=family.get("clarify_needed", []))))
    if not candidates:
        return _fallback(store, engine_model, question)
    best = max(strength for strength, _, _ in candidates)
    top = [(priority, card) for strength, priority, card in candidates if strength == best]
    if any(priority for priority, _ in top):
        chosen = [card for priority, card in top if priority]
    else:
        clarify = top[0][1]
        return _response("clarify", clarify.text, clarify_needed=clarify.discriminator, basis="card")
    for card in chosen:
        for rule in card.excludes:
            if any(_matches(stems, key) for key in rule["keys"]):
                return _response("abstain", rule["message"], basis="card")
    seen: dict[str, None] = {}
    for card in chosen:
        for evidence_id in card.evidence_ids:
            seen.setdefault(evidence_id)
    citations = store.citations(list(seen))
    claims = [{"kind": card.kind, "text": card.text, "citation_ids": card.evidence_ids} for card in chosen]
    families = {card.family for card in chosen if card.family}
    message = next(
        (family_hits[name].families[name].get("all_message") for name in families if name in family_hits
         if len([card for card in chosen if card.family == name]) > 1),
        None,
    ) or "Ответ по подтверждённой редакции руководства."
    return _response("answer", message, claims, citations, card_ids=[card.card_id for card in chosen], basis="card")


def _fallback(store: KnowledgeStore, engine_model: str, question: str) -> dict:
    hits = search(store, engine_model, question, limit=3)
    if not hits:
        return _response("abstain", "В подтверждённом руководстве нет ответа на этот вопрос. Передайте его мотористу.")
    places = "; ".join(
        f"{hit.document_id}, стр. {hit.pdf_page}" + (f" (печатная {hit.printed_page})" if hit.printed_page else "")
        for hit in hits
    )
    return _response("abstain", "Подтверждённого ответа нет. Похожие места, которые стоит посмотреть самому "
                     f"или передать мотористу: {places}.", related=[hit.evidence_id for hit in hits])


def cards_answer(store: KnowledgeStore, cards_path: Path, engine_model: str, question: str) -> dict | None:
    """Ответ по карточкам для ответчика стенда или None, если решать должен он.

    Возвращается только то, что решила сама карточка: ответ, уточнение по
    семейству («какой клапан?») или отказ по условию норматива. Чужая модель,
    спорная редакция и вопросы без карточки остаются прежнему ответчику.
    Карточки читаются при каждом вопросе: статус редакции и сверка фрагментов
    могли измениться после запуска. Негодный набор карточек не ломает ответ.
    """
    if not cards_path.exists():
        return None
    try:
        card_sets = [load_cards(store, cards_path)]
    except RegistryError:
        return None
    response = answer(store, card_sets, engine_model, question)
    if response.get("basis") != "card":
        return None
    # На стенде норматив показывается дословно, как в источнике: пересказ карточки
    # заменяется выдержкой, если у утверждения ровно одна цитата.
    excerpts = {item["citation_id"]: item["excerpt"] for item in response["citations"]}
    claims = [
        {**claim, "text": excerpts[claim["citation_ids"][0]]}
        if claim["kind"] == "norm" and len(claim["citation_ids"]) == 1
        else claim
        for claim in response["claims"]
    ]
    return {
        "disposition": response["disposition"],
        "message": response["message"],
        "claims": claims,
        "citations": response["citations"],
    }

