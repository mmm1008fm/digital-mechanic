"""Опечатки и неверная раскладка в вопросе механика.

Механик печатает на телефоне: «зазр впускного клапна», «pfpjh rkfgfyf». Слово
исправляется, только если его нет в руководствах этой модели, а в них есть ровно
одно самое частое слово на расстоянии одной правки (вставка, пропуск, замена или
перестановка соседних букв). Словарь берётся из подтверждённых руководств точной
модели двигателя, поэтому исправление не может привести слово из чужой модели.

Числа, единицы, коды деталей и модели не трогаются. Исправление не скрывается:
вызывающий код показывает механику, как понят вопрос.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from app.knowledge.registry import KnowledgeStore
from app.knowledge.search import applicable_revisions
from app.knowledge.text import STOPWORDS, stem_word

LETTERS = re.compile(r"[a-zа-яё]+", re.IGNORECASE)
CYRILLIC = re.compile(r"[а-яё]", re.IGNORECASE)
LATIN = re.compile(r"[a-z]", re.IGNORECASE)
MIN_WORD = 4
# Слова механика, которых в руководстве может не быть, но это не опечатки.
COMMON = {
    "почему", "зачем", "нормально", "норма", "годится", "намерил", "измерил", "получил", "опасно", "можно",
    "нужно", "сколько", "какой", "какая", "какое", "какие", "подскажи", "скажи", "покажи", "создай", "оформи",
    "заявка", "заявку", "ездить", "ехать", "доехать", "первым", "сначала", "делать", "помпа", "движок",
    "коленвал", "распредвал", "мотор", "тянуть", "ставить", "менять", "проверить", "проверять", "стоит",
    "мало", "много", "если", "этом", "этой", "здесь", "очень", "после", "перед", "через", "будет", "была", "было",
    # Эти слова задают намерение вопроса о перегоне и могут отсутствовать в руководстве.
    "перегнать", "дальше", "продолжать", "движение", "двигаться", "эксплуатировать", "эксплуатация",
    "база", "базу", "базы", "базе", "базой", "гараж", "гаража", "парк", "парка", "своим", "ходом",
}
_QWERTY = "`qwertyuiop[]asdfghjkl;'zxcvbnm,."
_JCUKEN = "ёйцукенгшщзхъфывапролджэячсмитьбю"
TO_CYRILLIC = str.maketrans(_QWERTY + _QWERTY.upper(), _JCUKEN + _JCUKEN.upper())
TO_LATIN = str.maketrans(_JCUKEN + _JCUKEN.upper(), _QWERTY + _QWERTY.upper())


@dataclass
class Vocabulary:
    words: Counter = field(default_factory=Counter)
    prefixes: set[str] = field(default_factory=set)

    def knows(self, word: str) -> bool:
        word = word.casefold().replace("ё", "е")
        if word in self.words or word in STOPWORDS or word in COMMON:
            return True
        stem = stem_word(word)
        return stem in self.prefixes or (len(stem) >= 6 and stem[:-1] in self.prefixes)


_CACHE: tuple[tuple, Vocabulary] | None = None


def vocabulary(store: KnowledgeStore, engine_model: str) -> Vocabulary:
    """Слова подтверждённых руководств модели. Пересобирается, когда меняется состав или число фрагментов."""
    global _CACHE

    pairs = applicable_revisions(store, engine_model).revisions
    with store.connect() as database:
        counts = tuple(
            database.execute(
                "SELECT COUNT(*) FROM fragments WHERE document_id = ? AND revision = ? AND verified = 1", pair
            ).fetchone()[0]
            for pair in pairs
        )
    key = (str(store.path), engine_model, tuple(pairs), counts)
    cached = _CACHE
    if cached is not None and cached[0] == key:
        return cached[1]

    vocab = Vocabulary()
    for document_id, revision in pairs:
        for row in store.fragments(document_id, revision):
            if row["verified"]:
                vocab.words.update(
                    word.casefold().replace("ё", "е") for word in LETTERS.findall(row["search_text"]) if len(word) >= 3
                )
    for word in vocab.words:
        stem = stem_word(word)
        vocab.prefixes.update(stem[:size] for size in range(min(4, len(stem)), len(stem) + 1))
    # Ключ и готовый словарь заменяются вместе, пока другие потоки читают прежнюю пару.
    _CACHE = (key, vocab)
    return vocab


def one_edit(left: str, right: str) -> bool:
    """Ровно одна правка между словами: вставка, пропуск, замена или перестановка соседних букв."""
    if left == right or abs(len(left) - len(right)) > 1:
        return False
    start = 0
    while start < min(len(left), len(right)) and left[start] == right[start]:
        start += 1
    a, b = left[start:], right[start:]
    if len(a) == len(b):
        return a[1:] == b[1:] or (len(a) >= 2 and a[0] == b[1] and a[1] == b[0] and a[2:] == b[2:])
    longer, shorter = (a, b) if len(a) > len(b) else (b, a)
    return longer[1:] == shorter


def _closest(word: str, vocab: Vocabulary) -> str | None:
    found = sorted(
        ((count, known) for known, count in vocab.words.items() if len(known) >= MIN_WORD - 1 and one_edit(word, known)),
        reverse=True,
    )
    if not found:
        # Опечатка в середине слова при другом окончании («выпукного» при «выпускной» в руководстве):
        # сравниваются основы, в вопрос подставляется слово из руководства.
        stem = stem_word(word)
        if len(stem) >= MIN_WORD:
            found = sorted(
                (
                    (count, known)
                    for known, count in vocab.words.items()
                    if len(known) >= MIN_WORD and one_edit(stem, stem_word(known))
                ),
                reverse=True,
            )
    if not found:
        return None
    best = [known for count, known in found if count == found[0][0]]
    # Два одинаково частых разных слова — не угадываем. Формы одного слова («клапан», «клапана») годится любая.
    if len({stem_word(known)[:4] for known in best}) > 1:
        return None
    return found[0][1]


def _fix_layout(question: str, vocab: Vocabulary) -> str | None:
    """Весь вопрос набран латиницей вместо кириллицы: «pfpjh rkfgfyf» → «зазор клапана»."""
    if CYRILLIC.search(question) or len(LATIN.findall(question)) < 4:
        return None
    if any(vocab.knows(word) for word in LETTERS.findall(question) if len(word) >= 3):
        return None  # латинские слова есть в руководстве (коды сигналов, обозначения)
    converted = question.translate(TO_CYRILLIC)
    words = [word for word in LETTERS.findall(converted) if len(word) >= 3]
    known = sum(vocab.knows(word) for word in words)
    return converted if words and known * 2 >= len(words) else None


def correct_question(store: KnowledgeStore, engine_model: str, question: str) -> tuple[str, list[tuple[str, str]]]:
    """Вопрос с исправленными словами и список правок «было → стало». Без правок список пуст."""
    vocab = vocabulary(store, engine_model)
    if not vocab.words:
        return question, []
    changes: list[tuple[str, str]] = []
    relaid = _fix_layout(question, vocab)
    if relaid is not None:
        changes.append((question, relaid))
        question = relaid

    def fix(match: re.Match) -> str:
        word = match.group(0)
        lowered = word.casefold().replace("ё", "е")
        if len(lowered) < MIN_WORD or not CYRILLIC.search(word) or LATIN.search(word) or vocab.knows(lowered):
            return word
        better = _closest(lowered, vocab)
        if better is None:
            return word
        changes.append((word, better))
        return better

    # Слово — только буквы: числа, единицы с точкой, коды деталей и обозначения с цифрами сюда не попадают.
    fixed = re.sub(r"(?<![\w-])[a-zа-яё]+(?![\w-])", fix, question, flags=re.IGNORECASE)
    return fixed, changes
