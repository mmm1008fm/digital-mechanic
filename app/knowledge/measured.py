"""Сравнение измеренного механиком значения с нормативом руководства.

«Зазор впускного клапана 0,45 мм, это нормально?» — в вопросе есть число
механика. Сначала проверяем карточки B1, затем ищем допуск в выдержке из
утверждённого руководства. Для сравнения по выдержке единица обязательна.

Что считается измерением: число с той же единицей, что у норматива, либо
число без единицы, когда в вопросе есть слова вроде «это нормально», «намерил».
Числа с другой единицей («на 2000 об/мин», «при 80 °C») — условия, а не
измерение. Диапазон в вопросе («0,25–0,30») — вопрос о самой норме.

Сравнение арифметическое и ничего не утверждает о двигателе: рядом идёт
дословная выдержка норматива со страницей и его условие, решение за механиком.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from app.diagnostics.answers import revision_conflict
from app.diagnostics.excerpts import MAX_CHARS, Asked, clean, excerpt
from app.diagnostics.questions import (
    SEARCH_DEPTH, Found, foreign, manual_evidence, other_models, page_head, pages, subject, tight, unapproved_revisions,
)
from app.knowledge.answer import ENGINE_CODE, Card, CardSet, answer, load_cards
from app.knowledge.extract import PART_CODE
from app.knowledge.registry import KnowledgeStore, RegistryError
from app.knowledge.search import applicable_revisions, search
from app.knowledge.text import UNITS, normalize_units

NUMBER = r"[0-9]+(?:[.,][0-9]+)?"
VALUE = re.compile(rf"(?<![\w.,])({NUMBER})(?![.,]?[0-9])\s*(zu[a-z0-9]+)?")
INTENT = re.compile(r"нормальн|в норме|норма\b|допуск|годит|много|мало|намер|измер|получ|показыва|выда[её]т|выставлен|стоит", re.IGNORECASE)
LOWER = re.compile(rf"^(?:не ниже|не менее|от)\s+({NUMBER})$")
UPPER = re.compile(rf"^(?:не более|не выше|до)\s+({NUMBER})$")
BOTH = re.compile(rf"^({NUMBER})\s*[–—-]\s*({NUMBER})$")


@dataclass(frozen=True)
class Limits[T: (float, Decimal)]:
    low: T | None
    high: T | None


def _number(text: str) -> float:
    return float(text.replace(",", "."))


def _show(value: float | Decimal) -> str:
    text = format(value, "f") if isinstance(value, Decimal) else f"{value:.3f}"
    return (text.rstrip("0").rstrip(".") if "." in text else text).replace(".", ",")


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
    if SPAN.search(text.translate(PDF_GLYPHS)):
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


def _verdict[T: (float, Decimal)](measured: T, limits: Limits[T], unit: str) -> str:
    if limits.low is not None and measured < limits.low:
        return f"ниже допуска на {_show(limits.low - measured)} {unit}"
    if limits.high is not None and measured > limits.high:
        return f"выше допуска на {_show(measured - limits.high)} {unit}"
    return "в допуске"


def _card_verdict(card_set: CardSet, response: dict, question: str) -> dict | None:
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

# Разбираем числа в исходном тексте: индексы совпадений нужны и для дословной
# цитаты, и для удаления замера из поискового запроса. Варианты единиц берём из B0.
PDF_GLYPHS = str.maketrans({"º": "°", "∙": "·", "": "·", "−": "-"})
EXTRA_UNITS = r"ом|л|град\.?|(?-i:[ВА])|[ва](?=\s*(?:$|[.,;?!]))"
UNIT = "(?:" + "|".join([*(pattern.pattern for pattern, _ in UNITS), EXTRA_UNITS]) + ")"
# Не сравниваем, например, мм/с, мм² или мм рт. ст. с линейными миллиметрами.
UNIT += r"(?![\w²³^]|\s*[/·*]|\s+рт\.)"
SIGNED = rf"[+-]?{NUMBER}"
START = r"(?<![\w.,/+±−-])"
SEPARATOR = r"(?:[-–—…]|\.{2,3}|\bдо\b)"
SPAN = re.compile(rf"{NUMBER}\s*(?:{UNIT}\s*)?(?:{SEPARATOR}|±|\+)\s*{SIGNED}", re.I)
READING = re.compile(rf"{START}(?P<value>{SIGNED})\s*(?P<unit>{UNIT})", re.I)
FILLER = re.compile(
    r"\b(?:у меня|это нормально|в норме|в допуске|нормально|норма|годится|намерил[аи]?|измерил[аи]?|"
    r"получил[аи]?|показывает)\b", re.I
)
CONDITION_PREFIX = re.compile(
    r"\bпри\s+(?:(?:температуре|давлении|частоте|оборотах)(?:\s+[а-яё]+){0,2}\s+)?$", re.I
)
OPERATING_UNITS = {"об/мин", "°C"}
DISPLAY_UNITS = {
    "zumm": "мм", "zunm": "Н·м", "zukgsm": "кгс·м", "zukgscmsq": "кгс/см²", "zukpa": "кПа",
    "zumpa": "МПа", "zubar": "бар", "zurpm": "об/мин", "zudegc": "°C", "град": "°C",
    "л": "л", "в": "В", "а": "А", "ом": "Ом",
}


def _unit(text: str) -> str:
    return DISPLAY_UNITS[normalize_units(text).strip().casefold().rstrip(".")]


@dataclass(frozen=True)
class Reading:
    value: Decimal
    unit: str
    query: str


def _reading(question: str) -> Reading | None:
    text = question.translate(PDF_GLYPHS)
    # Номера деталей и обозначения моделей должны сохраниться в запросе к руководству.
    masked = ENGINE_CODE.sub(lambda m: " " * len(m[0]), text)
    masked = PART_CODE.sub(lambda m: " " * len(m[0]), masked)
    if SPAN.search(masked):
        return None
    matches = list(READING.finditer(masked))
    readings = []
    pressure_question = re.search(r"\bдавлени[ея]\b", text, re.I)
    for match in matches:
        prefix = text[:match.start()]
        if re.search(r"\d\s+$", prefix):
            return None  # Нельзя прочитать «1 200 кПа» как «200 кПа».
        operating = _unit(match["unit"]) in OPERATING_UNITS
        if CONDITION_PREFIX.search(prefix) or (operating and (pressure_question or re.search(r"\bна\s*$", prefix, re.I))):
            continue
        readings.append(match)
    if len(readings) != 1:
        return None
    match = readings[0]
    cleaned = text
    for item in reversed(matches):
        start = item.start()
        if item is not match:
            condition = CONDITION_PREFIX.search(text[:start]) or re.search(r"\bна\s*$", text[:start], re.I)
            if condition:
                start = condition.start()
        cleaned = cleaned[:start] + " " + cleaned[item.end():]
    cleaned = " ".join(FILLER.sub(" ", cleaned).split()).strip(" ,?!.")
    return Reading(_decimal(match["value"]), _unit(match["unit"]), cleaned)


def measurement_question(question: str) -> str:
    """При отсутствии сопоставимого допуска обычный ответчик ищет выдержку по предмету замера."""
    reading = _reading(question)
    return f"Какой норматив {reading.query}?" if reading else question


TOLERANCE = re.compile(
    rf"{START}(?:(?P<bound>не\s+(?:ниже|менее|выше|более))\s+(?P<limit>{SIGNED})"
    rf"|(?:от\s+)?(?P<base>{SIGNED})\s*(?:{SEPARATOR}\s*(?P<end>{SIGNED})"
    rf"|±\s*(?P<delta>{NUMBER})|\+\s*(?P<plus>{NUMBER})\s*/\s*-\s*(?P<minus>{NUMBER})))"
    r"(?!\d|[.,]\d)", re.I
)
FOLLOWING_UNIT = re.compile(rf"(?:\s*;\s*(?:ед\.?|единица(?: измерения)?)\s*:)?\s*(?P<unit>{UNIT})", re.I)
# Единица в шапке одной ячейки: «Зазор, мм 0,85…1,00» или «Зазор, мм: 0,85…1,00».
HEADER_UNIT = re.compile(rf",\s*(?P<unit>{UNIT})\s*:?\s*$", re.I)


def _decimal(value: str) -> Decimal:
    return Decimal(value.replace(",", "."))


def _quoted_text(item: Found) -> str:
    """Вернуть единицу, если разбиение PDF на предложения отсекло «Ом» после числа."""
    text = item.excerpt.text
    if text[-1:].isdigit() and item.hit.kind == "paragraph":
        full = clean(item.hit.excerpt)
        start = full.find(text)
        if start != -1:
            tail = full[start + len(text):]
            if unit := re.match(rf"\s*{UNIT}", tail.translate(PDF_GLYPHS), re.I):
                return text + tail[:unit.end()]
    return text


def _limits(match: re.Match) -> Limits[Decimal] | None:
    if match["bound"]:
        value = _decimal(match["limit"])
        return Limits(value, None) if match["bound"].lower().endswith(("ниже", "менее")) else Limits(None, value)
    base = _decimal(match["base"])
    if match["end"]:
        high = _decimal(match["end"])
        return Limits(base, high) if base <= high else None
    return Limits(base - _decimal(match["delta"] or match["minus"]), base + _decimal(match["delta"] or match["plus"]))


def _other_excerpts(store: KnowledgeStore, model: str, asked: Asked, query: str, chosen: list[Found]):
    """Обычный ответчик добирает страницы с согласными числами. Для замера нужны и конкурирующие допуски."""
    selected = {item.hit.evidence_id for item in chosen}
    for hit, row, page in pages(store, search(store, model, query, SEARCH_DEPTH)):
        if hit.evidence_id in selected or foreign(model, page_head(page)):
            continue
        part = excerpt(row, [r for r in page if r["verified"]], asked)
        if part and part.own == len(asked) and tight(part) and not foreign(model, part.text):
            yield Found("norm", hit, part)


def _quoted_limits(quote: str, wanted: str):
    text = quote.translate(PDF_GLYPHS)
    for match in TOLERANCE.finditer(text):
        prefix = text[:match.start()]
        # «Ниже 40…80 кПа» описывает срабатывание сигнализатора. Это не диапазон нормы.
        if re.search(r"\b(?:ниже|выше|менее|более|при)\s*$", prefix, re.I):
            continue
        suffix = FOLLOWING_UNIT.match(text, match.end())
        unit = suffix or HEADER_UNIT.search(prefix)
        if not unit or _unit(unit["unit"]) != wanted:
            continue
        start = match.start() if suffix else unit.start("unit")
        end = suffix.end() if suffix else match.end()
        yield _limits(match), quote[start:end]


def _manual_verdict(store: KnowledgeStore, model: str, question: str, reading: Reading) -> dict | None:
    if any(other_models(store, model, question)) or any(
        m[0].casefold() != model.casefold() for m in ENGINE_CODE.finditer(question)
    ):
        return None
    applicable = applicable_revisions(store, model)
    if not applicable.revisions or unapproved_revisions(store, applicable, question):
        return None
    question_norm = f"Какой норматив {reading.query}?"
    asked, query = subject(question_norm, model)
    if not asked:
        return None
    found = manual_evidence(store, model, question_norm, asked, query)
    if not found:
        # Поиск «какой» использует свой короткий список единиц. Для Ом,
        # словесных единиц и других пропусков ищем по тому же предмету.
        found = manual_evidence(store, model, reading.query, asked, query)
    if not found or revision_conflict(applicable, (item.hit for item in found)):
        return None

    norms: dict[Limits[Decimal], str] = {}
    quotes = {}
    source_hits = []
    for item in [*found, *_other_excerpts(store, model, asked, query, found)]:
        quote = _quoted_text(item)
        matches = list(_quoted_limits(quote, reading.unit))
        if not matches:
            continue
        # Короткая выдержка может оборваться перед вторым предложением того же
        # абзаца («На выпуске ...»). Обе границы должны участвовать в уточнении.
        if item.hit.kind == "paragraph":
            paragraph = clean(item.hit.excerpt)
            if len(paragraph) <= MAX_CHARS and quote != paragraph and quote in paragraph and not foreign(model, paragraph):
                alternatives = list(_quoted_limits(paragraph, reading.unit))
                if {limits for limits, _ in alternatives} - {limits for limits, _ in matches}:
                    quote, matches = paragraph, alternatives
        for limits, text in matches:
            if limits is None:
                return None
            norms.setdefault(limits, text)
        quotes[item.hit.evidence_id] = quote
        source_hits.append(item.hit)
    if not norms or revision_conflict(applicable, source_hits):
        return None
    citations = [record | {"excerpt": quotes[record["citation_id"]]} for record in store.citations(list(quotes))]
    if len(norms) > 1:
        sources = " ".join(
            f"«{c['excerpt']}» ({c['document_id']}, ред. {c['document_revision']}, PDF с. {c['pdf_page']})."
            for c in citations
        )
        return {
            "disposition": "clarify", "claims": [], "citations": [],
            "message": f"Найдены разные допуски: {'; '.join(norms.values())}. {sources} "
                       "Уточните, к какому параметру и режиму относится замер.",
        }
    limits, norm = next(iter(norms.items()))
    verdict = _verdict(reading.value, limits, reading.unit)
    return {
        "disposition": "answer",
        "claims": [
            {"kind": "norm", "text": citations[0]["excerpt"], "citation_ids": [citations[0]["citation_id"]]},
            {"kind": "check", "text": f"Измерено {_show(reading.value)} {reading.unit}, норматив {norm}: {verdict}.",
             "citation_ids": [c["citation_id"] for c in citations]},
        ],
        "citations": citations,
        "message": f"Сравнение измеренного значения с нормативом руководства: {verdict}. "
                   "Сверьте условия измерения со страницей источника. Решение принимает механик.",
    }


def measured_verdict(store: KnowledgeStore, cards_path: Path | None, engine_model: str, question: str) -> dict | None:
    """Сработавшая карточка определяет весь ответ, включая уточнение или отказ."""
    if not re.search(r"[0-9]", question):
        return None
    if cards_path is not None:
        if not cards_path.exists():
            return None
        try:
            cards = load_cards(store, cards_path)
        except RegistryError:
            cards = None
        if cards and cards.engine_model == engine_model:
            response = answer(store, [cards], engine_model, question)
            if response.get("basis") == "card":
                return _card_verdict(cards, response, question)
    reading = _reading(question)
    if reading is None:
        return None
    try:
        return _manual_verdict(store, engine_model, question, reading)
    except sqlite3.Error:
        return None
