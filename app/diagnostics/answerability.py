"""Размерность и локальный предмет числового утверждения.

Грамматика содержит величины и единицы СИ, без кодов двигателей и деталей.
Отсутствие буквального предмета допускает семантическую оценку. Вложенное
упоминание предмета не подменяет явно названный головной предмет нормы.
"""

import re
from functools import lru_cache

import pymorphy3

# Названия физических величин, их единицы и грамматические формы.
# Группы не переводят величины и не вычисляют новые нормативы.
DIMENSIONS = {
    "pressure": (r"давлен\w*", r"(?:[км]?па|бар|кгс\s*/\s*см[²2])"),
    "volume": (r"объ[её]м\w*|[её]мкост\w*|вместимост\w*|литр\w*", r"(?:л|литр\w*|м[³3]|см[³3])"),
    "temperature": (r"температур\w*", r"(?:[°º\uf0b0]\s*[cс]|градус\w*\s+цельси\w*)"),
    "angle": (r"угол\w*", r"[°º\uf0b0](?!\s*[cс])"),
    "torque": (r"момент\w*(?:\s+затяжк\w*)?|затяжк\w*", r"(?:н\s*[·*.∙×\uf0d7]?\s*м|кгс\s*[·*.∙×\uf0d7]\s*м)"),
    "length": (r"зазор\w*|прогиб\w*|ход\w*|длин\w*|расстоян\w*", r"(?:мм|см|мкм)"),
    "frequency": (r"оборот\w*|частот\w*", r"(?:об\s*/\s*мин|мин\s*[-–−⁻]?\s*[1¹]|с\s*[-−⁻]\s*[1¹])"),
    "distance": (r"пробег\w*|километр\w*", r"(?:км|километр\w*)"),
    "mass": (r"масс\w*", r"(?:кг|г|тонн\w*)(?!\s*/)"),
    "consumption": (r"расход\w*", r"(?:[кгм]?г\s*/\s*(?:квт|ч)|л\s*/\s*(?:100\s*км|ч))"),
}
PATTERNS = {key: (re.compile(rf"(?<![\w])(?:{name})(?![\w])", re.I),
                  re.compile(rf"(?<![^\W\d_])(?:{unit})(?![^\W\d_])", re.I))
            for key, (name, unit) in DIMENSIONS.items()}
CONDITION = re.compile(r"\b(?:при|после|если|когда|чтобы)\b|\bа\s+то\b", re.I)
WORD = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")
BOUNDARY_LABEL = re.compile(r"(?:min|max|мин|макс)", re.I)


def sequence_supported(question: str, text: str) -> bool:
    """Отсылка к изображению не передаёт запрошенную последовательность."""
    if not re.search(r"\b(?:поряд\w*|последовательност\w*)\b", question, re.I):
        return True
    pointer = re.search(r"(?:поряд\w*|последовательност\w*)[^.!?]{0,100}\bрис(?:ун[а-яё]*)?\.?\s*\d", text, re.I)
    # Цепочка чисел в соседней инструкции может относиться к другому
    # предмету. Пока сам рисунок не разобран, она не доказывает его порядок.
    return pointer is None


def complete_measure_context(question: str, text: str) -> bool:
    """Постороннее числовое поле без предмета не считается целым контекстом.

    Не обрезаем соседнюю строку: она может содержать оговорку. Если вместо
    предмета остались только имя иной величины, единица и число, отказываем.
    Предложная связь и названный предмет этой проверкой не отбрасываются.
    """
    if ":" not in text:
        return True
    prefix, tail = text.rsplit(":", 1)
    if not re.fullmatch(r"\s*\d+(?:[.,]\d+)?\s*[.!?]?\s*", tail):
        return True
    asked = dimensions(question)
    if not asked:
        return True
    for name, (words, units) in PATTERNS.items():
        if name in asked:
            continue
        matches = list(words.finditer(prefix))
        if not matches:
            continue
        last = matches[-1]
        suffix = prefix[last.end():].strip(" ,;()")
        if not units.fullmatch(suffix):
            continue
        before = list(WORD.finditer(prefix[:last.start()]))
        while before and parse(before[-1][0]).tag.POS == "ADJF":
            before.pop()
        if before and parse(before[-1][0]).tag.POS == "PREP":
            continue
        return False
    return True


@lru_cache(maxsize=4096)
def norm_values(text: str) -> tuple:
    """Числа с единицей, без пересчёта; для проверки тождественности норм."""
    from decimal import Decimal
    result = []
    number = r"\d+(?:[.,]\d+)?"
    operator = re.compile(r"не\s+(?:менее|более|выше|ниже)|\b(?:минимальн\w*|максимальн\w*|номинальн\w*)", re.I)
    operators = tuple(operator.findall(text.casefold()))
    for dimension, (_, unit) in DIMENSIONS.items():
        pattern = rf"(?<![\w.,])({number}(?:\s*(?:[-–−…]|\.\.\.)\s*{number})?)\s*({unit})(?![^\W\d_])"
        for match in re.finditer(pattern, text, re.I):
            values = tuple(str(Decimal(n.replace(',', '.')).normalize()) for n in re.findall(number, match[1]))
            prefix = text[:match.start()].rstrip(" :–-\n")
            words = list(WORD.finditer(prefix))
            noun = next((w for w in reversed(words) if parse(w[0]).tag.POS == "NOUN"), None)
            scope = ()
            if noun is not None:
                # Ближайшая именная группа, включая её определения. Это
                # различает одинаковые числа на впуске и выпуске.
                i = words.index(noun)
                start = i
                while start and parse(words[start - 1][0]).tag.POS == "ADJF":
                    start -= 1
                scope = tuple(parse(w[0]).normal_form for w in words[start:i + 1])
            unit_key = re.sub(r"\s+", "", match[2]).casefold()
            clause = re.split(r"[;!?]|(?<!\d)\.(?!\d)", prefix)[-1]
            local_operators = tuple(operator.findall(clause.casefold()))
            result.append((dimension + ":" + unit_key, values, scope, (operators, local_operators)))
    return tuple(sorted(result))


def contextual_norm(question: str, selected, alternatives):
    """Предпочесть полную оговорку при доказанном совпадении парных норм.

    Кандидаты уже прошли предметную проверку и семантический порог. Нельзя
    переносить условие на другую цитату: возвращается исходный блок целиком.
    Одиночная норма с новой явной областью исполнения требует уточнения.
    """
    target = head(question)
    asked = dimensions(question)
    key = norm_values(selected.statement)
    if not key or not target:
        return selected
    lemmas = lambda text: {parse(w[0]).normal_form for w in WORD.finditer(text)}
    quantities = {parse(m[0]).normal_form for name, (pattern, _) in PATTERNS.items()
                  if name in asked for m in pattern.finditer(selected.statement)}

    def context(block):
        prefix = block.quote.split(block.statement, 1)[0] if block.statement in block.quote else ""
        for sentence in re.split(r"[.!?]", prefix):
            words = list(WORD.finditer(sentence))
            verb = next((i for i, w in enumerate(words) if parse(w[0]).tag.POS == "INFN"), None)
            if (verb is not None and quantities & lemmas(sentence)
                    and not any(parse(w[0]).tag.POS == "VERB" for w in words)
                    and any(parse(w[0]).tag.POS == "PREP" for w in words[verb + 1:])):
                return True
        return False

    paired = (len(key) >= 2 and len({item[0] for item in key}) == 1
              and all(item[2] for item in key) and len({item[2] for item in key}) == len(key))
    if paired and not context(selected):
        for block in alternatives:
            if norm_values(block.statement) == key and context(block):
                return block
    selected_values = {(d, v, op) for d, v, _, op in key}
    for block in alternatives:
        other = norm_values(block.statement)
        if len(other) != 1 or (other[0][0], other[0][1], other[0][3]) not in selected_values:
            continue
        named = next((m for name, (pattern, _) in PATTERNS.items()
                      if name in asked and (m := pattern.search(block.statement))), None)
        if named is None or target not in lemmas(block.statement):
            continue
        prefix = block.statement[:named.start()]
        words = list(WORD.finditer(prefix))
        if not words or parse(words[0][0]).tag.POS != "PREP":
            continue
        boundary = next((i for i, word in enumerate(words) if parse(word[0]).tag.POS in ("CONJ", "VERB")), len(words))
        qualifiers = {parse(w[0]).normal_form for w in words[:boundary]
                      if parse(w[0]).tag.POS == "ADJF" and "Apro" not in parse(w[0]).tag}
        # Новое определение в явной вводной области нельзя считать общим
        # свойством двигателя. При отсутствии его в запросе и выбранном
        # утверждении область остаётся неразрешённой.
        if qualifiers - lemmas(question) - lemmas(selected.statement):
            return None
        if qualifiers and qualifiers <= lemmas(question):
            return block
    return selected


@lru_cache(maxsize=1)
def morphology():
    return pymorphy3.MorphAnalyzer()


@lru_cache(maxsize=16384)
def analyses(word: str):
    return morphology().parse(word.casefold())


def parse(word: str):
    return analyses(word)[0]


@lru_cache(maxsize=8192)
def dimensions(text: str, *, units_only: bool = False) -> set[str]:
    return {name for name, (words, units) in PATTERNS.items()
            if units.search(text) or (not units_only and words.search(text))}


def focus(question: str) -> str:
    # Условие до вопросительного слова сохраняется; пояснение после него не
    # становится предметом запроса. Полный вопрос остаётся у reranker.
    wh = re.search(r"\b(?:как\w*|сколько)\b", question, re.I)
    start = wh.start() if wh else 0
    end = CONDITION.search(question, start)
    return question[:end.start()] if end else question


def noun_after(text: str, offset: int) -> str | None:
    for word in WORD.finditer(text, offset):
        if re.search(r"[\d;.!?:]", text[offset:word.start()]):
            return None
        p = parse(word[0])
        if p.tag.POS == "PREP":
            return None
        if p.tag.POS == "NOUN":
            return p.normal_form
    return None


@lru_cache(maxsize=4096)
def head(question: str) -> str | None:
    text = focus(question)
    wh = re.search(r"\b(?:как\w*|сколько)\b", text, re.I)
    if wh:
        text = text[wh.start():]
    action = action_head(text)
    if action:
        return action
    for words, _ in PATTERNS.values():
        match = words.search(text)
        if match:
            return noun_after(text, match.end())
    if wh and wh[0].casefold() == "сколько":
        return noun_after(text, wh.end() - wh.start())
    return None


@lru_cache(maxsize=4096)
def action_head(text: str) -> str | None:
    """Явно названный предмет глагольной инструкции."""
    for word in WORD.finditer(text):
        if parse(word[0]).tag.POS in ("INFN", "VERB"):
            candidate = noun_after(text, word.end())
            if candidate:
                # В «произвести затяжку болтов» имя операции не является
                # предметом. Следующий родительный задаёт сам крепёж.
                offset = word.end()
                while dimensions(candidate):
                    named = next((w for w in WORD.finditer(text, offset)
                                  if parse(w[0]).normal_form == candidate), None)
                    if named is None:
                        break
                    dependent = noun_after(text, named.end())
                    if dependent is None:
                        break
                    candidate, offset = dependent, named.end()
                return candidate
    return None


@lru_cache(maxsize=4096)
def nominal_chains(text: str) -> list[list[str]]:
    """Именные цепочки без предлогов; отглагольное -ние не считается деталью."""
    # Номер позиции на рисунке не разрывает связь «болт (2) корпуса».
    text = re.sub(r"\(\s*\d+(?:\s*[,–-]\s*\d+)*\s*\)", "", text)
    chains, chain = [], []
    offset = 0
    for word in WORD.finditer(text):
        p = parse(word[0])
        if re.search(r"[\d;.!?:,]", text[offset:word.start()]) or p.tag.POS in ("PREP", "CONJ", "VERB", "INFN"):
            if chain:
                chains.append(chain)
            chain = []
        if p.tag.POS == "NOUN" and not p.normal_form.endswith(("ние", "тие")) and not BOUNDARY_LABEL.fullmatch(word[0]):
            chain.append(p.normal_form)
        offset = word.end()
    return chains + ([chain] if chain else [])


@lru_cache(maxsize=4096)
def modifiers(text: str, noun: str, *, participles: bool = False) -> set[str]:
    previous = []
    forms = ("ADJF", "ADJS", "PRTF", "PRTS") if participles else ("ADJF", "ADJS")
    for word in WORD.finditer(text):
        p = parse(word[0])
        adjectives = [a for a in analyses(word[0]) if a.tag.POS in forms and "Apro" not in a.tag]
        if adjectives and p.normal_form != noun:
            previous.extend(adjectives)
            continue
        if p.tag.POS == "NOUN":
            if p.normal_form == noun:
                # Именительный и винительный неодушевлённых форм омонимичны.
                # Первый морфологический разбор не разрешает эту неоднозначность.
                cases = {a.tag.case for a in analyses(word[0]) if a.tag.POS == "NOUN"}
                return {a.normal_form for a in previous if a.tag.POS in forms
                        and (a.tag.case is None or a.tag.case in cases)}
            previous = []
        elif p.tag.POS in ("PREP", "CONJ", "VERB", "INFN"):
            previous = []
        else:
            previous.append(p)
    return set()


def has_measure(text: str) -> bool:
    return bool(dimensions(text, units_only=True))


def relations_compatible(question: str, statement: str, context: str = "") -> tuple[bool, str]:
    """Явная именная связь, включая предмет в вводной фразе списка."""
    statement_lemmas = {parse(word[0]).normal_form for word in WORD.finditer(statement)}
    actual_chains = nominal_chains(statement)
    for wanted in nominal_chains(focus(question)):
        for left, right in zip(wanted, wanted[1:]):
            if any((left, right) in list(zip(actual, actual[1:])) for actual in actual_chains):
                continue
            for actual in actual_chains:
                if left in actual and right not in actual:
                    start = actual.index(left)
                    if start + 1 < len(actual) and actual[start + 1] not in wanted:
                        return False, "different_attachment"
                    if start and right not in statement_lemmas and actual[start - 1] not in wanted and not dimensions(left):
                        # Определитель может находиться во вводной фразе
                        # исходного блока, когда сама норма содержит анафору.
                        if not any((left, right) in list(zip(chain, chain[1:])) for chain in nominal_chains(context)):
                            return False, "instrument_attachment"
                if left in actual and right in actual:
                    start, end = actual.index(left), actual.index(right)
                    if end > start + 1 and any(noun not in wanted for noun in actual[start + 1:end]):
                        return False, "nested_relation"
    return True, "compatible"


def comparison_supported(question: str, statement: str) -> bool:
    """Перечень свойств не доказывает запрошенную сравнительную связь."""
    def comparatives(text):
        return {parse(word[0]).normal_form for word in WORD.finditer(text)
                if parse(word[0]).tag.POS == "COMP"}

    return comparatives(question) <= comparatives(statement)


def compatible(question: str, statement: str, context: str = "", *, require_measure: bool = True) -> tuple[bool, str]:
    if not comparison_supported(question, statement):
        return False, "comparison"
    asked = dimensions(focus(question))
    given = dimensions(statement, units_only=True)
    if asked and not asked & given and (given or require_measure):
        return False, "dimension"
    # «Сколько вещества» запрашивает количество, а не его давление или нагрев.
    # При явном имени иной величины применяется обычная проверка размерности.
    if not asked and re.search(r"\bсколько\b", focus(question), re.I):
        if given and not given & {"volume", "mass"}:
            return False, "amount_dimension"
    # Операторы границ являются частью измеряемой величины. Норматив на
    # промежуточном режиме не отвечает на запрос минимума или максимума.
    for operator in (r"минимальн\w*|наименьш\w*", r"максимальн\w*|наибольш\w*", r"номинальн\w*"):
        if re.search(rf"\b(?:{operator})\b", focus(question), re.I) and not re.search(rf"\b(?:{operator})\b", statement, re.I):
            return False, "quantity_operator"
    # Норма изменения от исходного состояния требует этого состояния в вопросе.
    # Числовой диапазон «от 2 до 4» исходным состоянием не считается.
    transition = re.search(r"\b(?:от|с)\s+([^.;]{1,100}?)\s+до\s+([^.;]{1,50})", statement, re.I)
    if transition and not transition[1][:1].isdigit() and has_measure(statement):
        if not re.search(r"\b(?:от|с)\b.+\bдо\b", question, re.I):
            return False, "unrequested_transition"
    measures = [(match.start(), name) for name, (pattern, _) in PATTERNS.items()
                for match in [pattern.search(statement)] if match]
    first_measure = min(measures)[1] if measures else None
    prefix = statement[:min(measures)[0]] if measures else ""
    if any(parse(w[0]).tag.POS in ("NOUN", "VERB", "INFN") for w in WORD.finditer(prefix)):
        first_measure = None
    if asked and first_measure and first_measure not in asked:
        return False, "condition_dimension"
    relation, reason = relations_compatible(question, statement, context)
    if not relation:
        return False, reason
    for words, _ in PATTERNS.values():
        match = words.search(focus(question))
        if match:
            noun = parse(match[0].split()[0]).normal_form
            requested, actual = modifiers(focus(question), noun), modifiers(statement, noun)
            if requested and actual and requested.isdisjoint(actual):
                return False, "modifier"
    target = head(question)
    if target:
        # Номер позиции задаёт ссылку, а не название детали. Для вопроса с
        # родительным определителем требуется разрешить эту ссылку в блоке.
        if re.search(r"\(\s*\d+(?:\s*[,–-]\s*\d+)*\s*\)", statement):
            source_lemmas = {parse(word[0]).normal_form for word in WORD.finditer(context or statement)}
            for chain in nominal_chains(focus(question)):
                for left, right in zip(chain, chain[1:]):
                    if left == target and right not in source_lemmas:
                        return False, "unresolved_figure_subject"
        # Вводное действие перед нормой может относиться к инструменту или
        # разметке. Предмет нормы задаёт действие в том же числовом обороте.
        measured = [part for part in re.split(r"[:;]|(?<!\d),(?!\d)", statement)
                    if dimensions(part, units_only=True) & asked
                    and re.search(r"\d", part) and action_head(part)]
        actual_heads = [action_head(part) for part in measured] or [action_head(statement)]
        actual_head = actual_heads[0]
        if any(actual and actual != target and not dimensions(actual) and not dimensions(target)
               for actual in actual_heads):
            return False, "action_subject"
        # Проверяется только явно присутствующая связь. Перефразирование без
        # совпадения существительного остаётся задачей модели релевантности.
        lemmas = {parse(word[0]).normal_form for word in WORD.finditer(statement)}
        if target in lemmas:
            if actual_head and actual_head != target and not dimensions(actual_head):
                return False, "nested_action_subject"
    return True, "compatible"


def grounded_scope(question: str, knows) -> bool:
    """Родительный определитель задаёт изделие, к которому относится деталь.

    Проверяется область, явно заданная именной цепочкой. Отдельные слова,
    действия и отсутствующие перефразы предмета этим правилом не запрещаются.
    Словарь строится по всему руководству выбранного двигателя.
    """
    chain = []
    adjective = []
    preposition = False
    for word in WORD.finditer(focus(question)):
        p = parse(word[0])
        if p.tag.POS in ("PREP", "CONJ", "VERB", "INFN"):
            chain = []
            adjective = []
            preposition = p.tag.POS == "PREP"
        elif p.tag.POS == "ADJF" and "Apro" not in p.tag:
            adjective.append((word[0], p))
        elif p.tag.POS == "NOUN":
            scoped = (len(chain) >= 2 and p.tag.case == "gent") or (
                preposition and p.tag.case in ("loct", "datv"))
            if scoped and any(not knows(raw) and not knows(adj.normal_form) for raw, adj in adjective):
                return False
            if chain and not knows(word[0]) and not knows(p.normal_form):
                return False
            chain.append(p.normal_form)
            adjective = []
    return True


QUANTITY_NAMES = {"pressure": "давление", "volume": "объем", "temperature": "температура",
                  "angle": "угол",
                  "torque": "момент затяжки", "length": "зазор ход длина", "frequency": "частота вращения",
                  "distance": "пробег", "mass": "масса", "consumption": "расход"}


def measurement_query(question: str) -> str | None:
    """Единица задаёт имя величины для поиска, без перечня деталей или моделей."""
    named = dimensions(focus(question))
    if not named and re.search(r"\bсколько\b", focus(question), re.I):
        named = {"volume", "mass"}
    if not named:
        return None
    labels = " ".join(QUANTITY_NAMES[name] for name in sorted(named))
    target = head(question)
    chain = next((chain for chain in nominal_chains(focus(question)) if target in chain), [])
    return " ".join([labels, *chain])
