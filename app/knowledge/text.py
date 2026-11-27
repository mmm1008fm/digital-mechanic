"""Нормализация русского технического текста для лексического поиска B0.

Словоформы сводятся к основе Snowball, единицы измерения к одному
написанию, коды деталей и модели не дробятся, слова с переносом на границе
строк склеиваются. Сам текст фрагмента не меняется. Одна и та же функция
применяется к фрагментам при импорте и к вопросу при поиске.
"""

from __future__ import annotations

import re
from threading import local

import snowballstemmer

_STEMMERS = local()

# Порядок важен: длинные написания раньше коротких.
UNITS = [
    (re.compile(r"кгс\s*[·*.]?\s*м\b", re.IGNORECASE), " zukgsm "),
    (re.compile(r"кгс\s*/\s*см\s*(?:²|2|\^2)", re.IGNORECASE), " zukgscmsq "),
    (re.compile(r"(?<![a-zа-яё])н\s*[·*.]?\s*м(?![a-zа-яё])", re.IGNORECASE), " zunm "),
    (re.compile(r"ньютон[а-яё]*[\s-]*метр[а-яё]*", re.IGNORECASE), " zunm "),
    (re.compile(r"(?<![a-zа-яё])кпа(?![a-zа-яё])", re.IGNORECASE), " zukpa "),
    (re.compile(r"килопаскал[а-яё]*", re.IGNORECASE), " zukpa "),
    (re.compile(r"(?<![a-zа-яё])мпа(?![a-zа-яё])", re.IGNORECASE), " zumpa "),
    (re.compile(r"(?<![a-zа-яё])бар(?![a-zа-яё])", re.IGNORECASE), " zubar "),
    (re.compile(r"(?<![a-zа-яё])мм(?![a-zа-яё])", re.IGNORECASE), " zumm "),
    (re.compile(r"миллиметр[а-яё]*", re.IGNORECASE), " zumm "),
    (re.compile(r"об\s*/\s*мин", re.IGNORECASE), " zurpm "),
    (re.compile(r"°\s*[cс]|градус[а-яё]*(?:\s+цельси[а-яё]*)?", re.IGNORECASE), " zudegc "),
]

PART_CODE = re.compile(r"\b[0-9]{3,4}\.[0-9]{6,7}(?:-[0-9]{2})?\b")
WORD = re.compile(r"[0-9]+(?:[.,][0-9]+)?|[a-zа-яё]+", re.IGNORECASE)
# Перенос слова на границе строк PDF: «кла- панов». Только строчные буквы по обе стороны.
HYPHENATION = re.compile(r"([а-яё]{2,})-\s+(?!или\b)([а-яё]{2,})")

STOPWORDS = {
    "а", "в", "во", "и", "или", "к", "ко", "на", "над", "не", "ни", "о", "об", "от", "по", "под", "при",
    "про", "с", "со", "у", "для", "до", "из", "за", "же", "ли", "то", "что", "как", "какой", "какая",
    "какое", "какие", "каков", "какова", "каким", "каком", "это", "этот", "эта", "есть", "быть", "нужно",
    "надо", "можно", "мне", "я", "мы", "вы", "он", "она", "оно", "они", "его", "её", "их", "все",
    "всё", "сколько", "где", "когда", "чем", "чему", "чего", "который", "которая", "которые",
}


def find_codes(text: str) -> list[str]:
    return sorted(set(PART_CODE.findall(text)))


def normalize_units(text: str) -> str:
    text = text.replace("ё", "е").replace("Ё", "Е")
    for pattern, replacement in UNITS:
        text = pattern.sub(replacement, text)
    return text


def join_hyphenation(text: str) -> str:
    """«кла- панов» -> «клапанов панов».

    Вторая часть остаётся отдельным словом: в таблицах после переноса часто идёт
    слово соседнего столбца, а не продолжение. Числа и обозначения не меняются.
    """
    return HYPHENATION.sub(r"\1\2 \2", text)


def stem_word(word: str) -> str:
    """Snowball меняет внутреннее состояние, поэтому каждому потоку нужен свой экземпляр."""
    stemmer = getattr(_STEMMERS, "russian", None)
    if stemmer is None:
        stemmer = _STEMMERS.russian = snowballstemmer.stemmer("russian")
    return stemmer.stemWord(word)


def terms(text: str) -> list[str]:
    """Основы слов, числа и единицы без стоп-слов."""
    text = PART_CODE.sub(" ", normalize_units(join_hyphenation(text)))
    result = []
    for token in WORD.findall(text):
        token = token.lower()
        if token in STOPWORDS:
            continue
        if token.startswith("zu"):
            result.append(token)
        elif token[0].isdigit():
            result.append("n" + token.replace(",", "d").replace(".", "d"))
        elif len(token) == 1:
            continue
        else:
            result.append(stem_word(token))
    return result


def query_terms(text: str) -> list[str]:
    """Термы вопроса для FTS5: длинные основы ищутся по префиксу без последней буквы.

    Snowball даёт для «клапан» и «клапана» разные основы (`клапан`, `клапа`).
    Префикс `клапа*` находит обе.
    """
    result = []
    for term in dict.fromkeys(terms(text)):
        if is_exact(term):
            result.append(f'"{term}"')
        elif len(term) >= 5:
            result.append(f'"{term[:-1]}"*')
        else:
            result.append(f'"{term}"')
    return result


def is_exact(term: str) -> bool:
    """Единицы и числа сравниваются точно, без префикса."""
    return term.startswith("zu") or (term[:1] == "n" and term[1:2].isdigit())
