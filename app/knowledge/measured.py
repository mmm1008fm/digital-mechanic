"""Сравнение измеренного механиком значения с нормативом руководства.

«Зазор впускного клапана 0,45 мм, это нормально?» — в вопросе есть число
механика. Если на вопрос отвечает ровно одна карточка с нормативом, сервер
сравнивает число с допуском и говорит: в допуске, ниже или выше, и на сколько.

Что считается измерением: число с той же единицей, что у норматива, либо
число без единицы, когда в вопросе есть слова вроде «это нормально», «намерил».
Числа с другой единицей («на 2000 об/мин», «при 80 °C») — условия, а не
измерение. Диапазон в вопросе («0,25–0,30») — вопрос о самой норме.

Сравнение арифметическое и ничего не утверждает о двигателе: рядом идёт
дословная выдержка норматива со страницей и его условие, решение за механиком.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from app.knowledge.answer import ENGINE_CODE, Card, answer, load_cards
from app.knowledge.extract import PART_CODE
from app.knowledge.registry import KnowledgeStore, RegistryError
from app.knowledge.text import normalize_units

NUMBER = r"[0-9]+(?:[.,][0-9]+)?"
VALUE = re.compile(rf"(?<![\w.,])({NUMBER})(?![.,]?[0-9])\s*(zu[a-z0-9]+)?")
RANGE = re.compile(rf"{NUMBER}\s*[–—-]\s*{NUMBER}")
INTENT = re.compile(r"нормальн|в норме|норма\b|допуск|годит|много|мало|намер|измер|получ|показыва|выда[её]т|выставлен|стоит", re.IGNORECASE)
LOWER = re.compile(rf"^(?:не ниже|не менее|от)\s+({NUMBER})$")
UPPER = re.compile(rf"^(?:не более|не выше|до)\s+({NUMBER})$")
BOTH = re.compile(rf"^({NUMBER})\s*[–—-]\s*({NUMBER})$")


@dataclass(frozen=True)
class Limits:
    low: float | None
    high: float | None


def _number(text: str) -> float:
    return float(text.replace(",", "."))


def _show(value: float) -> str:
    return f"{value:.3f}".rstrip("0").rstrip(".").replace(".", ",")


def parse_limits(value: str) -> Limits | None:
    """Допуск из значения норматива: «0,25–0,30», «не ниже 100», «не более 0,15»."""
    text = " ".join(value.casefold().split())
    if found := BOTH.match(text):
        low, high = _number(found[1]), _number(found[2])
        return Limits(low, high) if low <= high else None
    if found := LOWER.match(text):
        return Limits(_number(found[1]), None)
    if found := UPPER.match(text):
        return Limits(None, _number(found[1]))
    return None


def find_measurement(question: str, unit: str) -> tuple[float, bool] | None:
    """Число механика и признак, что единица названа. None, если измерения в вопросе нет или оно неоднозначно."""
    text = PART_CODE.sub(" ", ENGINE_CODE.sub(" ", question))
    if RANGE.search(text):
        return None
    wanted = normalize_units(unit).strip()
    found = [(match[1], match[2]) for match in VALUE.finditer(normalize_units(text))]
    same_unit = [value for value, token in found if token == wanted]
    if len(same_unit) == 1:
        return _number(same_unit[0]), True
    bare = [value for value, token in found if token is None]
    if not same_unit and len(bare) == 1 and INTENT.search(question):
        return _number(bare[0]), False
    return None


def _verdict(measured: float, limits: Limits, unit: str) -> str:
    if limits.low is not None and measured < limits.low:
        return f"ниже допуска на {_show(limits.low - measured)} {unit}"
    if limits.high is not None and measured > limits.high:
        return f"выше допуска на {_show(measured - limits.high)} {unit}"
    return "в допуске"


def measured_verdict(store: KnowledgeStore, cards_path: Path | None, engine_model: str, question: str) -> dict | None:
    """Ответ со сравнением или None, если в вопросе нет измерения либо норматив выбрать нельзя."""
    if cards_path is None or not cards_path.exists() or not re.search(r"[0-9]", question):
        return None
    try:
        card_set = load_cards(store, cards_path)
    except RegistryError:
        return None
    response = answer(store, [card_set], engine_model, question)
    if response.get("basis") != "card":
        return None
    by_id: dict[str, Card] = {card.card_id: card for card in card_set.cards}
    norms = [by_id[card_id] for card_id in response.get("card_ids", []) if by_id[card_id].norm]
    units = {card.norm["unit"] for card in norms}
    probe = next((find_measurement(question, unit) for unit in units), None) if len(units) == 1 else None
    if response["disposition"] != "answer":
        # Уточнение по семейству («какой клапан?») и отказ по условию норматива важнее сравнения,
        # но только если в вопросе действительно есть измерение хотя бы в одной из единиц карточек.
        any_unit = {card.norm["unit"] for card in card_set.cards if card.norm}
        if any(find_measurement(question, unit) for unit in any_unit):
            return {key: response[key] for key in ("disposition", "message", "claims", "citations")}
        return None
    if probe is None:
        return None
    measured, unit_named = probe
    if len(norms) != 1:
        stages = "; ".join(f"{card.text.split(' ', 2)[0]} {card.text.split(' ', 2)[1]} {card.norm['value']} {card.norm['unit']}" for card in norms)
        return {
            "disposition": "clarify",
            "message": f"Под вопрос подходят несколько нормативов ({stages}). Уточните, с каким из них сравнить {_show(measured)}.",
            "claims": [],
            "citations": [],
        }
    card = norms[0]
    limits = parse_limits(card.norm["value"])
    if limits is None:
        return None
    unit = card.norm["unit"]
    citations = [item for item in response["citations"] if item["citation_id"] in card.evidence_ids]
    verdict = _verdict(measured, limits, unit)
    assumed = "" if unit_named else f" Единица в вопросе не названа, принята как в руководстве: {unit}."
    return {
        "disposition": "answer",
        "message": (
            f"Сравнение измеренного значения с нормативом руководства: {verdict}. "
            f"Условие норматива: {card.norm['condition']}. Если измерение сделано в других условиях, "
            "сравнение не действует. Решение принимает механик."
        ),
        "claims": [
            {
                "kind": "norm",
                "text": citations[0]["excerpt"] if len(citations) == 1 else card.text,
                "citation_ids": [item["citation_id"] for item in citations],
            },
            {
                "kind": "check",
                "text": f"Измерено {_show(measured)} {unit}, норматив {card.norm['value']} {unit}: {verdict}.{assumed}",
                "citation_ids": [item["citation_id"] for item in citations],
            },
        ],
        "citations": citations,
    }
