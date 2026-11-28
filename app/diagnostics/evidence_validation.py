"""Общая проверка предмета, области и целого контекста найденной нормы."""

import re
from dataclasses import replace

from app.diagnostics import answerability as a, manual_blocks as m
from app.diagnostics.excerpts import clean


def heading(row) -> bool:
    text = clean(row["text"])
    return (row["kind"] == "heading" or (len(a.WORD.findall(text)) >= 2 and text == text.upper())
            or bool(re.match(r"(?:[А-ЯЁ]{2,}[- ]+){1,}[А-ЯЁ]{2,}(?=\s+[А-ЯЁ][а-яё])", text)))


def context_boundary(row) -> bool:
    # При склейке заголовка с первым предложением он может остаться абзацем.
    # Этот слабый признак останавливает расширение, но не задаёт исполнение.
    return heading(row) or bool(re.match(
        r"^[А-ЯЁ][а-яё-]+(?:\s+[а-яё-]+){0,3}\s+(?=[А-ЯЁ][а-яё])", clean(row["text"])))


def qualified_codes(question: str):
    return [match for match in re.finditer(r"\b[^\W\d_]+[-–]?\d[\w.-]*", question)
            if not a.dimensions(match[0], units_only=True)]


def qualification_spans(question: str):
    spans = [match.span() for match in qualified_codes(question)]
    words = list(a.WORD.finditer(question))
    for left, right in zip(words, words[1:]):
        if (a.parse(left[0]).tag.POS in ("NOUN", None) and a.parse(right[0]).tag.POS == "NUMR"
                and not a.dimensions(left[0])):
            spans.append((left.start(), right.end()))
    return spans


def scope_passage(store, question: str, block):
    """Явно заданное исполнение ранжируется вместе с исходным объявлением."""
    spans = qualification_spans(question)
    if not spans:
        return block.passage
    phrases = [question[start:end].casefold() for start, end in spans]
    rows = store.fragments(block.hit.document_id, block.hit.revision)
    preceding = []
    for row in rows:
        if row["pdf_page"] > block.hit.pdf_page or (row["pdf_page"] == block.hit.pdf_page and row["ordinal"] > block.ordinal):
            break
        text = clean(row["text"])
        if row["verified"] and any(phrase in text.casefold() for phrase in phrases):
            preceding.append(text)
    return " ".join([*preceding[-1:], block.passage])


def qualified(question: str, rows) -> bool:
    """Явное обозначение исполнения требует опоры во всём документе.

    Не выводим эквивалентность обозначений из похожести модели двигателя.
    Проверка касается кодов и именных обозначений с числительным.
    """
    text = " ".join(clean(r["text"]) for r in rows if r["verified"])
    compact = re.sub(r"[\W_]", "", text).casefold()
    for code in qualified_codes(question):
        if re.sub(r"[\W_]", "", code[0]).casefold() not in compact:
            return False
    words = list(a.WORD.finditer(question))
    source_pairs = None
    for left, right in zip(words, words[1:]):
        if (a.parse(left[0]).tag.POS in ("NOUN", None) and a.parse(right[0]).tag.POS == "NUMR"
                and not a.dimensions(left[0])):
            if source_pairs is None:
                tokens = [a.parse(w[0]).normal_form for w in a.WORD.finditer(text)]
                source_pairs = set(zip(tokens, tokens[1:]))
            if (a.parse(left[0]).normal_form, a.parse(right[0]).normal_form) not in source_pairs:
                return False
    return True


def qualification_scope(question: str, preceding) -> bool:
    """Ближайший заголовок исполнения ограничивает последующие строки.

    Совпадения в другой главе того же документа недостаточно.
    """
    def pairs(text):
        result = {}
        for start, end in qualification_spans(text):
            value = text[start:end]
            code = re.fullmatch(r"([^\W\d_]+)[-–]?(\d[\w.-]*)", value)
            if code:
                key = code[1].casefold()
                result[key] = code[2].casefold().rstrip(".")
            else:
                words = list(a.WORD.finditer(value))
                if len(words) == 2:
                    result[a.parse(words[0][0]).normal_form] = a.parse(words[1][0]).normal_form
        return result

    wanted = pairs(question)
    for row in reversed(preceding):
        if not heading(row):
            continue
        actual = pairs(row["text"])
        for key in set(wanted) & set(actual):
            if wanted.pop(key) != actual[key]:
                return False
        if not wanted:
            break
    return True


def local_modifiers(question: str, statement: str) -> bool:
    """Противоречащие определения одной явно названной детали."""
    asked = a.focus(question)
    nouns = {a.parse(w[0]).normal_form for w in a.WORD.finditer(asked) if a.parse(w[0]).tag.POS == "NOUN"}
    for noun in nouns:
        wanted, actual = a.modifiers(asked, noun, participles=True), a.modifiers(statement, noun, participles=True)
        if wanted and actual and wanted.isdisjoint(actual):
            return False
    return True


def dependent(text: str, statement: str) -> bool:
    """Грамматически зависимый соседний абзац, без словаря деталей и условий."""
    target, actual = a.head(statement), a.head(text)
    if target and actual and target != actual and not a.dimensions(actual) and not a.dimensions(target):
        return False
    words = list(a.WORD.finditer(text))
    infinitive = any(a.parse(w[0]).tag.POS == "INFN" for w in words)
    preposition = any(a.parse(w[0]).tag.POS == "PREP" for w in words)
    shared = {a.parse(w[0]).normal_form for w in a.WORD.finditer(statement)} & {
        a.parse(w[0]).normal_form for w in words if a.parse(w[0]).tag.POS == "NOUN"}
    return bool((infinitive and preposition)
                or (words and a.parse(words[0][0]).tag.POS == "PREP" and a.CONDITION.search(text))
                or (a.CONDITION.search(text) and shared))


def preceding_condition(text: str, statement: str) -> bool:
    """Ближайшее указание перед действием может называть другой объект.

    Например, остановка двигателя перед проверкой крепления. Временная
    предложная группа задаёт область следующего действия в том же разделе.
    """
    words = list(a.WORD.finditer(text))
    if not words or a.parse(words[0][0]).tag.POS not in {"INFN", "PREP"}:
        return False
    temporal = bool(words and a.parse(words[0][0]).normal_form in {"перед", "после"}
                    and any(a.parse(w[0]).tag.POS == "INFN" for w in words))
    return temporal or dependent(text, statement)


def amount_roles(question: str, text: str) -> bool:
    """Условия количества требуют той же предложной роли в локальной цитате.

    Размерность и релевантность не доказывают, что вместимость является
    количеством для указанной операции. Проверяется только явно запрошенное
    условие количества, а не все существительные вопроса.
    """
    if not a.dimensions(a.measurement_query(question) or "") & {"volume", "mass"}:
        return True
    def roles(value):
        result = set()
        preposition = None
        first = False
        for word in a.WORD.finditer(value):
            parsed = a.parse(word[0])
            if parsed.tag.POS == "PREP":
                preposition = parsed.normal_form
                first = True
            elif parsed.tag.POS == "NOUN" and preposition:
                if first or parsed.tag.case == "gent":
                    result.add((preposition, parsed.normal_form))
                    first = False
                else:
                    preposition = None
            elif parsed.tag.POS in ("VERB", "INFN", "CONJ"):
                preposition = None
        return result

    # Направление заливки не является условием количества. Условия операции
    # и включённые либо исключённые компоненты сохраняют предложную роль.
    destinations = {"в", "во", "на"}
    wanted = {(prep, noun) for prep, noun in roles(question)
              if prep not in destinations and not a.dimensions(noun)}
    if not wanted <= roles(text):
        return False
    nouns = lambda value: {a.parse(word[0]).normal_form for word in a.WORD.finditer(value)
                           if a.parse(word[0]).tag.POS == "NOUN"}
    for noun in nouns(question) & nouns(text):
        requested = a.modifiers(question, noun, participles=True)
        if not requested <= a.modifiers(text, noun, participles=True):
            return False
    return True


def bound_sequences(text: str) -> bool:
    """Несколько числовых последовательностей требуют отдельной привязки.

    Плоский текст таблицы с общей шапкой такой связи не сохраняет. Единственная
    последовательность в целой исходной цитате остаётся допустимой.
    """
    sequences = re.findall(r"(?<!\d)\d+(?:\s*[-–]\s*\d+){2,}(?!\d)", text)
    return len(set(re.sub(r"\s", "", value) for value in sequences)) <= 1


def action_supported(question: str, statement: str, context: str) -> bool:
    """Нечисловое действие требует предмета и явно запрошенной операции.

    Совпадение названия детали не делает сборку ответом о её замене.
    Используются те же группы слов, что в штатном поиске.
    """
    from app.diagnostics.questions import GENERIC, INTENT_WORDS, subject
    from app.knowledge.text import terms
    from app.diagnostics.excerpts import similar
    if not a.action_head(statement):
        return False
    target = a.head(question)
    nouns = {a.parse(w[0]).normal_form for w in a.WORD.finditer(context)
             if a.parse(w[0]).tag.POS == "NOUN"}
    if target and target not in nouns:
        return False
    if not target:
        asked_nouns = {a.parse(w[0]).normal_form for w in a.WORD.finditer(question)
                       if a.parse(w[0]).tag.POS == "NOUN" and not set(terms(w[0])) & GENERIC}
        if not asked_nouns & nouns:
            return False
    # Однозначно заданная ремонтная операция должна присутствовать в ответе.
    # Общие «делать» и «проверить» не задают способ ремонта.
    operations = [w[0] for w in a.WORD.finditer(question)
                  if a.parse(w[0]).tag.POS == "INFN"
                  and not set(terms(w[0])) & (GENERIC | INTENT_WORDS)]
    if not operations:
        return True
    groups, _ = subject(" ".join(operations), "")
    source = terms(statement)
    if any(similar(wanted, actual) for group in groups for wanted in group for actual in source):
        return True
    # Строка «состояние; действие» доказывает способ устранения явно
    # названного состояния. Причину нельзя заменить одним именем детали.
    if ";" in statement:
        condition = statement.split(";", 1)[0]
        first_noun = lambda text: next((a.parse(w[0]).normal_form for w in a.WORD.finditer(text)
                                       if a.parse(w[0]).tag.POS == "NOUN"), None)
        noun = first_noun(condition)
        wanted = a.modifiers(question, noun) if noun else set()
        if (noun and noun == first_noun(question) and wanted
                and wanted <= a.modifiers(condition, noun)
                and not any(a.parse(w[0]).tag.POS in ("INFN", "VERB") for w in a.WORD.finditer(condition))):
            return True
    return False


def support_block(block, row, quote):
    hit = replace(block.hit, evidence_id=row["evidence_id"], pdf_page=row["pdf_page"],
                  printed_page=row["printed_page"], kind=row["kind"], section=row["section"],
                  table_caption=row["table_caption"], excerpt=quote)
    return m.Block(hit, quote, quote, quote, row["ordinal"], False)


def engine_scope(rows, position: int, model: str, foreign) -> bool:
    """Область наследуется от последней явной шапки с обозначением модели,
    включая шапку в середине страницы и на предыдущей странице."""
    for row in reversed(rows[:position + 1]):
        if heading(row):
            if foreign(model, row["text"]):
                return False
            brand = re.match(r"[^\W\d]+", model)
            if brand and re.search(rf"\b{re.escape(brand[0])}\s*[-–−]\s*\d", row["text"], re.I):
                break
    return True


def validate(store, model: str, question: str, block, foreign, *, require_measure=True):
    """Один этап после любого способа поиска. Возвращает цитаты с реальными страницами."""
    rows = store.fragments(block.hit.document_id, block.hit.revision)
    position = next((i for i, r in enumerate(rows) if r["evidence_id"] == block.hit.evidence_id), None)
    if (position is None or not qualified(question, rows)
            or not qualification_scope(question, rows[:position + 1])):
        return []
    anchor = rows[position]
    if not engine_scope(rows, position, model, foreign):
        return []
    if (not a.compatible(question, block.statement, block.quote, require_measure=require_measure)[0]
            or not local_modifiers(question, block.statement)):
        return []
    block = m.source_context(store, block)
    block = m.source_table(store, block, model)
    if (not a.compatible(question, block.statement, block.quote, require_measure=require_measure)[0]
            or not local_modifiers(question, block.statement)):
        return []
    if any(foreign(model, sentence) for sentence in m.sentences(block.quote)):
        return []
    linked = []
    quote = block.quote
    # Условие перед нормой имеет ту же силу, что условие после неё.
    # Останавливаемся на новой теме, пункте или структурной границе.
    for previous in reversed(rows[:position]):
        text = clean(previous["text"])
        if text in quote:
            continue
        if (previous["pdf_page"] != anchor["pdf_page"] or context_boundary(previous)
                or previous["kind"] != "paragraph" or not previous["verified"]
                or m.ITEM.match(text) or not text.endswith((".", "!", "?", ";"))
                or not preceding_condition(text, block.statement)):
            break
        if foreign(model, text):
            return []
        quote = text + "\n" + quote
        if len(quote) > m.MAX_BLOCK_CHARS:
            return []
    # Самостоятельный номер отделяет соседние пункты, но сохраняет условие
    # перед списком. Эта связь нужна также буквальному пути без collect.
    if re.match(r"^\d+[).]\s", clean(anchor["text"])):
        preceding = position - 1
        while preceding >= 0 and rows[preceding]["pdf_page"] == anchor["pdf_page"] and m.ITEM.match(rows[preceding]["text"]):
            preceding -= 1
        if preceding >= 0:
            intro = rows[preceding]
            text = clean(intro["text"])
            if (intro["pdf_page"] == anchor["pdf_page"] and intro["kind"] == "paragraph"
                    and intro["verified"] and not heading(intro) and m.list_condition(text)
                    and text.endswith((".", "!", "?", ";")) and text not in quote):
                if foreign(model, text):
                    return []
                linked.append(support_block(block, intro, text))
    # Пункт в начале страницы сохраняет вводную фразу на её собственной странице.
    page_rows = [r for r in rows if r["pdf_page"] == anchor["pdf_page"]]
    first = next((r for r in page_rows if not heading(r)), None)
    if first is not None and first["evidence_id"] == anchor["evidence_id"]:
        previous = next((r for r in reversed(rows[:position]) if r["kind"] != "toc"), None)
        if previous is not None and context_boundary(previous):
            previous = None
        if (previous is not None and previous["verified"]
                and ((m.ITEM.match(quote) and clean(previous["text"]).endswith(":"))
                     or (previous["pdf_page"] < anchor["pdf_page"]
                         and clean(previous["text"]).endswith((".", "!", "?", ";"))
                         and dependent(clean(previous["text"]), block.statement)))):
            if foreign(model, previous["text"]):
                return []
            linked.append(support_block(block, previous, clean(previous["text"])))
        elif m.ITEM.match(quote) and not re.match(r"^\d+[).]\s", quote):
            return []
    # Самостоятельная строка после нормы может задавать условие без повторения
    # названия детали. Сохраняем соседние ненумерованные абзацы до новой нормы
    # или структурной границы, в том числе на следующей физической странице.
    added = 0
    for i in range(position + 1, len(rows)):
        following = rows[i]
        text = clean(following["text"])
        if text in quote:
            continue
        if (context_boundary(following) or following["kind"] != "paragraph" or not following["verified"]
                or m.ITEM.match(text) or foreign(model, text)):
            break
        if text.endswith(":") or re.match(r"^\d+(?:\.\d+)+\b", text):
            break
        if not dependent(text, block.statement):
            break
        if not text.endswith((".", "!", "?", ";")):
            return []
        if following["pdf_page"] == anchor["pdf_page"]:
            quote = clean(quote + " " + text)
        else:
            linked.append(support_block(block, following, text))
        added += 1
        if len(quote) > m.MAX_BLOCK_CHARS or added > 6:
            return []
    block = replace(block, quote=quote, hit=replace(block.hit, excerpt=quote))
    all_text = " ".join([*(b.quote for b in linked), quote])
    if (not a.sequence_supported(question, all_text)
            or not a.complete_measure_context(question, all_text)
            or not m.balanced(all_text)
            or not amount_roles(question, block.statement)
            or not bound_sequences(all_text)):
        return []
    return [*linked, block]
