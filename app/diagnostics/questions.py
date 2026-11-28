"""Ответ на вопрос механика по руководствам модели двигателя из текущего снимка.

Точный поиск дополнен локальной моделью релевантности численных норм.
Размерность, явные именные связи и область двигателя проверяются до модели.
Ответ сохраняет исходный блок с условиями и физическую страницу документа.

Вопрос без названного узла («почему это опасно», «можно ли доехать», «что
проверить») относится к отклонению сессии: предмет берётся из карточки кода
отклонения. Описание от ML в поиск и в ответ не попадает. Уточнение нужно,
если вопрос назван про другую модель из базы или неподтверждённую редакцию,
а также если для модели допустимы несколько редакций одного руководства.
"""

import re
import sqlite3
from dataclasses import dataclass, replace
from itertools import pairwise

from app.diagnostics.answers import (
    Composer,
    Draft,
    Evidence,
    abstain,
    clarify,
    compose_verbatim,
    revision_conflict,
)
from app.diagnostics.assessment import CardSet, load_cards
from app.diagnostics.excerpts import (
    REFERENCE,
    Asked,
    Excerpt,
    clean,
    excerpt,
    marks,
    similar,
    tightness,
    has_value,
)
from app.diagnostics.models import Answer, Citation, ClaimKind, DiagnosticResult
from app.knowledge.registry import STATUSES, KnowledgeStore
from app.knowledge.search import Applicability, SearchHit, applicable_revisions, search
from app.knowledge.text import terms

SEARCH_DEPTH = 30
MAX_EVIDENCE = 3
MAX_PARTS = 6  # строк одной таблицы или шагов одного раздела в ответе
Intent = str | None  # risk | cause | check | repair


def stems(words: str) -> frozenset[str]:
    return frozenset(terms(words))


# Слова без предмета: опоры в выдержке не требуют.
GENERIC = stems(
    "подскажи скажи назови перечисли ставить норма норматив значение величина нужен должен должна должно должны "
    "двигатель мотор машина автомобиль работа работать рабочий правильно такой вместо"
)
# Слова намерения: задают тип ответа, предмет берётся из остальных слов или из отклонения сессии.
INTENT_WORDS = stems(
    "причина почему опасно опасность риск грозит последствия проверить проверять сначала делать начать "
    "ехать ездить доехать перегнать дальше продолжать движение двигаться эксплуатировать эксплуатация "
    "устранить исправить починить ремонт ремонтировать отклонение неисправность поломка случай"
)
INTENT_PHRASES = re.compile(
    r"своим ходом|в первую очередь|(?:на|до|в)\s+(?:баз[уы]|гараж[а]?|парк[а]?|сто)\b|в ч[её]м дело|из-за чего",
    re.IGNORECASE,
)
INTENTS: list[tuple[str, re.Pattern[str]]] = [
    (
        "risk",
        re.compile(
            r"\bможно\b|\bнельзя\b|опасн|\bриск|гроз[ия]т|последств|допуска|допустимо\b|разреш|запрещ", re.IGNORECASE
        ),
    ),
    ("cause", re.compile(r"причин|\bпочему\b|из-за чего|отчего|в ч[её]м дело", re.IGNORECASE)),
    ("check", re.compile(r"\bчто\s+(?:\w+\s+)?(?:провер|смотреть|делать)|с чего начать", re.IGNORECASE)),
    ("repair", re.compile(r"устранить|исправить|починить|отремонтировать|\bчто\s+(?:менять|заменить)", re.IGNORECASE)),
]
QUANTITY = re.compile(r"\b(?:как(?:ой|ая|ое|ие|ого|им|ом|ую|ими)|каков\w*|сколько)\b(?!\s+образом)", re.IGNORECASE)
PROCEDURE = re.compile(r"^\s*как\b|каким образом|порядок|последовательност", re.IGNORECASE)
# Запрет, допуск или последствие: без них выдержка не отвечает на «можно ли» и «чем опасно».
VERDICT = re.compile(
    r"не допуска|запреща|нельзя|недопустим|не разреша|не рекомендуется|допускается|разрешается|опасн|привед[её]т|"
    r"приводит|во избежание|из строя|категорически|немедленно|останов|\bриск",
    re.IGNORECASE,
)
# Слова механика и слова руководств об одном и том же.
SYNONYMS = [
    stems(words)
    for words in (
        "затягивать затянуть затяжка",
        "заправка заправочный емкость объем вместимость",
        "горит горящий гореть загорается загорание светится",
        "низкое низкий ниже пониженное падает упало недостаточное",
        "высокое высокий повышенное",
        "перегревается перегрев",
        "дымит дымление дымность дым",
        "стучит стук",
        "регулировать отрегулировать регулировка",
        "менять заменить замена",
        "тосол антифриз охлаждающая",
    )
]
# Действие механика к словам руководства, но не обратно: «залить воду» не ответ на «какая ёмкость».
ONE_WAY = [(stems("заливать залить заправлять"), stems("заправочный емкость объем вместимость"))]
SHORTHAND = [
    (re.compile(r"\bГБЦ\b", re.IGNORECASE), "головки цилиндров"),
    (re.compile(r"\bОЖ\b"), "охлаждающей жидкости"),
    (re.compile(r"\bколенвал(\w*)", re.IGNORECASE), "коленчатого вала"),
    (re.compile(r"\bраспредвал(\w*)", re.IGNORECASE), "распределительного вала"),
    (re.compile(r"\bпомп[аыуе]\b", re.IGNORECASE), "водяного насоса"),
]
# Так руководства формулируют норматив: на вопрос «какой» такая выдержка отвечает скорее, чем упоминание по ходу дела.
NORMATIVE = re.compile(
    r"должн|в пределах|не менее|не более|не ниже|не выше|составля|равн|номинальн|моментом", re.IGNORECASE
)
POINTER = re.compile(r"см\.\s*«[^»]*»")  # отсылка к другому месту руководства сама на вопрос не отвечает
CONDITION = re.compile(r"\bпри\s+(?:[^\W\d]+\s+){0,2}[^\W\d]+", re.IGNORECASE)
SEQUENCE = re.compile(r"\d(?:\s?[-–]\s?\d){2,}")
NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
CONTEXT_KINDS: dict[str, tuple[ClaimKind, ...]] = {
    "risk": ("risk",),
    "cause": ("cause",),
    "check": ("check", "norm"),
    "repair": ("repair",),
}
CONTEXT_SUBJECT = {"risk": "рисков и ограничений", "cause": "причин", "check": "проверок", "repair": "способов ремонта"}
# Порядок ответа по ТЗ: гипотезы, проверки с допусками, возможный ремонт, ограничения.
KIND_ORDER: list[ClaimKind] = ["cause", "check", "norm", "repair", "risk"]
NOT_FOUND = (
    "В подтверждённых руководствах для модели {model} не нашлось ответа на этот вопрос. "
    "Посмотрите доступные материалы или передайте вопрос мотористу на дефектовку."
)
DEFECTION = "Рекомендуется дефектовка: передайте машину мотористу."


@dataclass(frozen=True)
class Found:
    kind: ClaimKind
    hit: SearchHit
    excerpt: Excerpt
    score: tuple = ()  # чем меньше, тем лучше выдержка отвечает на вопрос
    ordinal: int = 0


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
    def selected_alias(name: str) -> bool:
        normalized = re.sub(r"[^\w]", "", name).casefold()
        choices = [value for value in known.values()
                   if re.sub(r"[^\w]", "", value).casefold().startswith(normalized)]
        return len(choices) == 1 and choices[0].casefold() == engine_model.casefold()

    found = {model for model in found if model.casefold() != engine_model.casefold() and not selected_alias(model)}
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


def intent_of(question: str) -> Intent:
    return next((name for name, pattern in INTENTS if pattern.search(question)), None)


def subject(question: str, model: str) -> tuple[Asked, str]:
    """Значимые слова вопроса с синонимами и поисковый запрос с теми же синонимами."""
    text = re.sub(re.escape(model), " ", question, flags=re.IGNORECASE) if model else question
    for pattern, full in SHORTHAND:
        text = pattern.sub(full, text)
    asked: Asked = []
    for term in dict.fromkeys(terms(INTENT_PHRASES.sub(" ", text))):
        if term in GENERIC or term in INTENT_WORDS:
            continue
        same = [group for group in SYNONYMS if any(similar(term, word) for word in group)]
        same += [to for since, to in ONE_WAY if any(similar(term, word) for word in since)]
        group = frozenset({term}).union(*same)
        if group not in asked:
            asked.append(group)
    extra = " ".join(sorted({word for group in asked for word in group if len(group) > 1}))
    return asked, f"{text} {extra}"


def pages(store: KnowledgeStore, hits: list[SearchHit]) -> list[tuple[SearchHit, sqlite3.Row, list[sqlite3.Row]]]:
    """Фрагмент каждой находки вместе с остальными фрагментами его страницы."""
    rows = store.evidence([hit.evidence_id for hit in hits])
    cache: dict[tuple[str, str, int], list[sqlite3.Row]] = {}
    with store.connect() as database:
        for hit in hits:
            key = (hit.document_id, hit.revision, hit.pdf_page)
            if key not in cache:
                cache[key] = database.execute(
                    "SELECT * FROM fragments WHERE document_id = ? AND revision = ? AND pdf_page = ? ORDER BY ordinal",
                    key,
                ).fetchall()
    return [(hit, rows[hit.evidence_id], cache[hit.document_id, hit.revision, hit.pdf_page]) for hit in hits]


def claim_kind(intent: Intent, quantity: bool, procedure: bool, hit: SearchHit, found: Excerpt) -> ClaimKind:
    """Тип задаёт вопрос, а не случайное слово фрагмента. Строка таблицы и число с единицей — норматив."""
    if intent in ("risk", "cause"):
        return intent
    if quantity or found.valued or hit.kind == "table_row":
        return "norm"
    if intent == "repair" or (procedure and intent != "check"):
        return "repair"
    return "check"


def foreign(model: str, text: str) -> bool:
    """Текст назван для других модификаций той же марки, а модель сессии в нём не названа."""
    text = re.sub(r"[–−]", "-", text)
    brand, code = re.match(r"([^\W\d]*)[-\s]*(.*)", model).groups()
    if not brand or not code:
        return False
    named = [
        name for found in re.findall(rf"{brand}\s?-\s?(\d[\w./-]*)", text, re.IGNORECASE) for name in found.split("/")
    ]
    if re.search(rf"{brand}-\s", text, re.IGNORECASE):
        # Шапка таблицы по модификациям: марка и коды разнесены по строкам, «УМ-  УМ-  …  71201-40  71221».
        named += re.findall(rf"(?<![\d.,]){code[:2]}\d+[\w-]*", text)
    names = [name.rstrip(".,-").casefold() for name in named]
    code = code.casefold()
    return bool(names) and code not in names


def page_head(page: list[sqlite3.Row]) -> str:
    return " ".join(" ".join(row["text"].split())[:200] for row in page[:2])


def numbers(text: str) -> set[str]:
    """Значения для сверки страниц. Целые до 10 («±2°», «1 раз», «в два приёма») совпадают случайно и не в счёт."""
    return {
        found.replace(",", ".").rstrip("0").rstrip(".") if "," in found or "." in found else found
        for found in NUMBER.findall(REFERENCE.sub(" ", text))
        if not found.isdigit() or int(found) >= 10
    }


def tight(found: Excerpt) -> bool:
    """Чем меньше слов вопроса в выдержке, тем плотнее они должны стоять."""
    if found.own <= 2:
        return found.spread <= 1 and not found.joined  # «(масс). 4. Для двигателей» не «масса двигателя»
    return found.spread <= (found.own + 1 if found.joined else 2 * found.own)


def conditional(asked: Asked, text: str) -> bool:
    """Слова вопроса стоят только в условии: «расход топлива при номинальной мощности» не значение мощности."""
    return not tightness(marks(asked, CONDITION.sub(" ", NUMBER.sub(" ", text))))[0]


def phrases(question: list[str], text: str) -> int:
    """Сколько пар соседних слов вопроса стоят рядом и в выдержке."""
    pairs = set(pairwise(terms(POINTER.sub(" ", text))))
    return sum(any(similar(a, c) and similar(b, d) for c, d in pairs) for a, b in pairwise(question))


def literal_evidence(store: KnowledgeStore, model: str, question: str, asked: Asked, query: str) -> list[Found]:
    """Выдержки, каждая из которых сама покрывает вопрос: лучшая, части того же ответа и согласные с ней по числам."""
    intent = intent_of(question)
    quantity = intent not in ("risk", "cause") and QUANTITY.search(question) is not None
    procedure = PROCEDURE.search(question) is not None
    condition = CONDITION.search(question) is not None
    accept = VERDICT.search if intent == "risk" else None
    tail = "open" if intent == "cause" else "steps" if procedure and not quantity else None
    words = terms(question)
    hints = [frozenset({term}) for term in dict.fromkeys(words) if term in GENERIC]
    if quantity and len(asked) == 1:
        # «Какая масса двигателя?»: одно слово без «двигателя» отвечало бы массой стартера, «Какой зазор?» — любым зазором.
        asked = [*asked, *hints]
        if len(asked) == 1:
            return []
    found, seen = [], set()
    for hit, row, page in pages(store, search(store, model, query, SEARCH_DEPTH)):
        part = excerpt(row, page, asked, accept, tail=tail)
        if part is None or not tight(part) or foreign(model, part.text) or foreign(model, page_head(page)):
            continue
        if part.text in seen:
            continue  # строки одной группы таблицы дают одну и ту же выдержку
        seen.add(part.text)
        if tail and part.bare:
            continue  # заголовок без шагов под ним на «как» и «почему» не отвечает
        if quantity and not (part.valued or (part.numeric and (hit.kind == "table_row" or SEQUENCE.search(part.text)))):
            continue
        if quantity and not condition and conditional(asked, part.core):
            continue
        score = (
            -part.own,
            part.spread,
            not (quantity and NORMATIVE.search(part.text)),
            -phrases(words, part.core),
            not (tail and part.lead),
            -tightness(marks(hints, part.core))[0],
            part.noise,
            hit.rank,
        )
        found.append(Found(claim_kind(intent, quantity, procedure, hit, part), hit, part, score, row["ordinal"]))
    found.sort(key=lambda item: item.score)
    if not found:
        return []
    # Строки одной таблицы или шаги одного раздела, покрывшие вопрос наравне с лучшей выдержкой, — части одного ответа:
    # выбрать из них одну значило бы ответить наугад. На «сколько» и «какой» идут только равные лучшей строке.
    parts = [item for item in found if item.excerpt.group]
    same = [
        item
        for item in parts
        if (item.hit.document_id, item.excerpt.group) == (parts[0].hit.document_id, parts[0].excerpt.group)
        and (not quantity or item.score[:2] == found[0].score[:2])
    ]
    same.sort(key=lambda item: (item.hit.pdf_page, item.ordinal))
    chosen = found[:1] if found[0] not in same else same[:MAX_PARTS]
    if not quantity:
        return chosen if found[0] in same else [*chosen, *same[:MAX_PARTS]]
    if len(chosen) > 1:
        return chosen
    value = numbers(chosen[0].excerpt.text)
    for item in found[1:]:
        shared = value & numbers(item.excerpt.text)
        agree = shared == value if len(value) <= 2 else len(shared) >= 2
        if value and agree and all(item.hit.pdf_page != other.hit.pdf_page for other in chosen):
            chosen.append(item)
    return chosen[:MAX_EVIDENCE]


def semantic_question(question: str, model: str) -> str:
    from app.diagnostics import manual_blocks
    semantic = manual_blocks.without_model(question, model)
    for pattern, full in SHORTHAND:
        semantic = pattern.sub(full, semantic)
    return semantic


def validated_blocks(store, model, question, blocks, *, ranked=False, kind=None):
    """Общий этап для найденных норм и источников карточки отклонения."""
    from app.diagnostics import answerability, manual_blocks, relevance, evidence_validation
    semantic = semantic_question(question, model)
    intent = intent_of(question)
    quantity = intent not in ("risk", "cause") and QUANTITY.search(question) is not None
    if not ranked:
        scorer = relevance.scorer()
        if scorer is None:
            return []
        values = scorer.score(semantic, [evidence_validation.scope_passage(store, semantic, block) for block in blocks])
        if any(value < relevance.MIN_RELEVANCE for value in values):
            return []
    result = []
    require_measure = ((kind == "norm") if kind else
                       intent != "risk" and (quantity or bool(answerability.dimensions(semantic))))
    for block in blocks:
        checked = evidence_validation.validate(store, model, semantic, block, foreign,
                                              require_measure=require_measure)
        if not checked:
            return []
        for item in checked:
            part = manual_blocks.as_excerpt(item)
            result.append(Found(kind or claim_kind(intent, quantity, PROCEDURE.search(question) is not None, item.hit, part),
                                item.hit, part, (), item.ordinal))
    return result


def manual_evidence(store: KnowledgeStore, model: str, question: str, asked: Asked, query: str) -> list[Found]:
    """Точный путь и семантический путь используют один контракт цитат и отказа."""
    from app.diagnostics import answerability, manual_blocks, relevance, evidence_validation

    semantic = semantic_question(question, model)
    intent = intent_of(question)
    quantity = intent not in ("risk", "cause") and QUANTITY.search(question) is not None

    def validated(blocks, *, ranked=False):
        return validated_blocks(store, model, question, blocks, ranked=ranked)

    literal = literal_evidence(store, model, question, asked, query)
    if literal:
        source_blocks = manual_blocks.collect(pages(store, [item.hit for item in literal]), foreign, model)
        selected = []
        for item in literal:
            available = [block for block in source_blocks if block.hit.evidence_id == item.hit.evidence_id
                         and answerability.compatible(semantic, block.statement, block.quote,
                                                      require_measure=quantity)[0]
                         and evidence_validation.local_modifiers(semantic, block.statement)]
            if not available:
                if not item.excerpt.valued and len(literal) > 1:
                    continue
                selected = []
                break
            words = set(terms(item.excerpt.core))
            block = max(available, key=lambda b: len(words & set(terms(b.statement))))
            if item.hit.kind == "table_row":
                block = replace(block, quote=item.excerpt.text, passage=item.excerpt.text)
            selected.append(block)
        if selected:
            accepted = validated(selected)
            if accepted:
                return accepted

    from app.knowledge.spelling import vocabulary
    if not answerability.grounded_scope(semantic, vocabulary(store, model).knows):
        return []
    _, semantic_query = subject(semantic, model)
    hits = search(store, model, semantic_query, SEARCH_DEPTH)
    measurement_query = answerability.measurement_query(semantic)
    if measurement_query:
        _, expanded_measurement = subject(measurement_query, model)
        extra = search(store, model, expanded_measurement, SEARCH_DEPTH)
        known = {hit.evidence_id for hit in hits}
        hits.extend(hit for hit in extra if hit.evidence_id not in known)
    found_pages = pages(store, hits)
    candidates = manual_blocks.collect(found_pages, foreign, model)
    candidates = [block for block in candidates
                  if answerability.compatible(semantic, block.statement, block.quote,
                                             require_measure=intent != "risk" and bool(measurement_query))[0]
                  and answerability.relations_compatible(semantic, block.quote)[0]
                  and (quantity or answerability.dimensions(semantic)
                       or evidence_validation.action_supported(semantic, block.statement, block.quote))
                  and (not quantity
                       or (has_value(block.statement) and (answerability.dimensions(block.statement, units_only=True) or SEQUENCE.search(block.statement)))
                       or (not measurement_query and evidence_validation.action_supported(semantic, block.statement, block.quote)))
                  and (intent != "risk" or VERDICT.search(block.statement))]
    candidates = manual_blocks.shortlist(candidates, semantic)
    restored = manual_blocks.restore_table_rows(store, candidates, found_pages, foreign, model)
    if restored != candidates:
        candidates = [block for block in restored
                      if answerability.compatible(semantic, block.statement, block.quote,
                                                 require_measure=intent != "risk" and bool(measurement_query))[0]
                      and evidence_validation.local_modifiers(semantic, block.statement)
                      and (quantity or answerability.dimensions(semantic)
                           or evidence_validation.action_supported(semantic, block.statement, block.quote))]
        candidates = manual_blocks.shortlist(candidates, semantic)
    if not candidates:
        return []
    scorer = relevance.scorer()
    if scorer is None:
        return []
    ranking_question = re.sub(r"^.*?\b(?=(?:как\w*|сколько)\b)", "", semantic, count=1, flags=re.I)
    ranking_question = re.split(r"\bа\s+то\b", ranking_question, maxsplit=1, flags=re.I)[0]
    if measurement_query:
        ranking_question = f"{ranking_question} {measurement_query}"
    values = scorer.score(ranking_question, [evidence_validation.scope_passage(store, semantic, block) for block in candidates])
    best = max(range(len(candidates)), key=values.__getitem__)
    if values[best] < relevance.MIN_RELEVANCE:
        return []
    accepted = [candidates[i] for i in sorted(range(len(candidates)), key=lambda i: -values[i])
                if values[i] >= relevance.MIN_RELEVANCE]
    block = answerability.contextual_norm(semantic, candidates[best], accepted)
    if block is None:
        return []
    return validated([block], ranked=True)


def card_evidence(
    store: KnowledgeStore, model: str, cards: CardSet, code: str, kinds: tuple[ClaimKind, ...]
) -> list[Found]:
    """Выдержки по запросам карточки отклонения: по одной на утверждение нужного типа."""
    found = []
    for claim in cards.cards[code].claims:
        if claim.kind not in kinds:
            continue
        need = [clean(part).casefold() for part in claim.require]
        asked = [frozenset({term}) for term in dict.fromkeys(terms(claim.query))]

        def accept(text: str, need: list[str] = need) -> bool:
            return all(part in text.casefold() for part in need)

        for hit, row, page in pages(store, search(store, model, claim.query, SEARCH_DEPTH)):
            part = excerpt(row, page, asked, accept, strict=False, tail=None if claim.kind == "norm" else "open")
            if part is not None:
                from app.diagnostics import answerability, manual_blocks
                semantic = semantic_question(claim.query, model)
                blocks = [block for block in manual_blocks.collect(pages(store, [hit]), foreign, model)
                          if block.hit.evidence_id == hit.evidence_id
                          and answerability.compatible(semantic, block.statement, block.quote, require_measure=False)[0]]
                if not blocks:
                    continue
                words = set(terms(claim.query))
                block = max(blocks, key=lambda b: len(words & set(terms(b.statement))))
                checked = validated_blocks(store, model, claim.query, [block], kind=claim.kind)
                if checked and all(accept(item.excerpt.text) for item in checked if item.hit.evidence_id == hit.evidence_id):
                    found.extend(checked)
                    break
    return found


def to_evidence(store: KnowledgeStore, found: list[Found]) -> list[Evidence]:
    """Цитаты по контракту MVP с короткой выдержкой вместо текста страницы. Повтор фрагмента отбрасывается."""
    unique = list({item.hit.evidence_id: item for item in found}.values())
    unique.sort(key=lambda item: KIND_ORDER.index(item.kind))
    records = store.citations([item.hit.evidence_id for item in unique])
    return [
        Evidence(item.kind, Citation.model_validate(record | {"excerpt": item.excerpt.text}))
        for item, record in zip(unique, records, strict=True)
    ]


def validated_card_answer(store: KnowledgeStore, model: str, question: str, answer: Answer) -> Answer:
    """Источники готовой карточки проходят тот же этап до возврата из API."""
    if answer.disposition != "answer":
        return answer
    from app.diagnostics import answerability, manual_blocks, relevance, evidence_validation
    semantic = semantic_question(question, model)
    approved = set(applicable_revisions(store, model).revisions)
    scorer = relevance.scorer()
    if scorer is None:
        return abstain(answer.result_id, NOT_FOUND.format(model=model))
    found, links = [], {}
    for citation in answer.citations:
        if (citation.document_id, citation.document_revision) not in approved:
            return abstain(answer.result_id, NOT_FOUND.format(model=model))
        row = store.evidence([citation.citation_id]).get(citation.citation_id)
        if row is None:
            return abstain(answer.result_id, NOT_FOUND.format(model=model))
        hit = SearchHit(1, citation.citation_id, model, citation.document_id, citation.document_revision,
                        citation.pdf_page, citation.printed_page, row["kind"], row["section"],
                        row["table_caption"], citation.excerpt, 0.0)
        blocks = [block for block in manual_blocks.collect(pages(store, [hit]), foreign, model)
                  if block.hit.evidence_id == hit.evidence_id
                  and answerability.compatible(semantic, block.statement, block.quote, require_measure=False)[0]
                  and evidence_validation.local_modifiers(semantic, block.statement)]
        if row["kind"] == "table_row":
            blocks = [replace(block, quote=citation.excerpt, passage=citation.excerpt) for block in blocks]
        if not blocks:
            return abstain(answer.result_id, NOT_FOUND.format(model=model))
        passages = [evidence_validation.scope_passage(store, semantic, block) for block in blocks]
        scores = scorer.score(semantic, passages)
        measurement = answerability.measurement_query(semantic)
        if measurement:
            expanded = scorer.score(f"{semantic} {measurement}", passages)
            scores = [max(raw, extra) for raw, extra in zip(scores, expanded, strict=True)]
        best = max(range(len(blocks)), key=scores.__getitem__)
        checked = (validated_blocks(store, model, question, [blocks[best]], ranked=True)
                   if scores[best] >= relevance.MIN_RELEVANCE else [])
        if not checked:
            return abstain(answer.result_id, NOT_FOUND.format(model=model))
        found.extend(checked)
        links[citation.citation_id] = [item.hit.evidence_id for item in checked]
    if not found:
        return abstain(answer.result_id, NOT_FOUND.format(model=model))
    evidence = to_evidence(store, found)
    citations = [item.citation for item in evidence]
    texts = {citation.citation_id: citation.excerpt for citation in citations}
    claims = []
    for claim in answer.claims:
        ids = list(dict.fromkeys(new for old in claim.citation_ids for new in links.get(old, [])))
        if claim.citation_ids and not ids:
            return abstain(answer.result_id, NOT_FOUND.format(model=model))
        text = "\n".join(texts[i] for i in ids) if claim.kind == "norm" else claim.text
        claims.append(claim.model_copy(update={"citation_ids": ids, "text": text}))
    return answer.model_copy(update={"claims": claims, "citations": citations})


def answer_question(
    store: KnowledgeStore,
    result: DiagnosticResult,
    question: str,
    compose: Composer = compose_verbatim,
    cards: CardSet | None = None,
) -> Answer:
    model = result.engine_model
    not_found = NOT_FOUND.format(model=model)
    observations: list[str] = []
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
        asked, query = subject(question, model)
        intent = intent_of(question)
        code = result.anomaly_code
        if not asked and (intent is None or code is None):
            return clarify(result.result_id, "Уточните, о какой детали, узле или параметре вопрос.")
        if not applicability.revisions:
            return abstain(result.result_id, not_found)
        if asked:
            found = manual_evidence(store, model, question, asked, query)
            message = f"Ответ по руководству для модели {model}. Сверьте значения со страницей источника."
            if not found:
                return abstain(result.result_id, not_found)
        else:
            cards = load_cards() if cards is None else cards
            if code not in cards.cards:
                return abstain(
                    result.result_id,
                    f"Данных недостаточно: для отклонения {code} нет проверенной карточки причин и проверок, "
                    f"а узел в вопросе не назван. {DEFECTION}",
                )
            found = card_evidence(store, model, cards, code, CONTEXT_KINDS[intent])
            if not found:
                return abstain(
                    result.result_id,
                    f"Данных недостаточно: в руководствах модели {model} не нашлось {CONTEXT_SUBJECT[intent]} "
                    f"по отклонению {code}. {DEFECTION}",
                )
            title = getattr(cards.cards[code], "title", None)
            observations = [f"Вопрос отнесён к отклонению сессии: {code}{f' «{title}»' if title else ''}."]
            message = (
                f"Ответ по отклонению {code} и руководству для модели {model}. Прямого ответа на вопрос в руководстве "
                "может не быть: ниже то, что оно говорит об этом отклонении. Решение принимает механик после проверок."
            )
        conflict = revision_conflict(applicability, (item.hit for item in found))
        if conflict:
            return clarify(result.result_id, conflict)
        evidence = to_evidence(store, found)
    except sqlite3.Error:
        return abstain(result.result_id, "База руководств недоступна. Передайте вопрос мотористу на дефектовку.")
    return compose(Draft(result.result_id, message, observations, evidence, question))
