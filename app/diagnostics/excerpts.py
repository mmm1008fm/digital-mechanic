"""Короткая выдержка из фрагмента руководства вокруг слов вопроса.

Вопрос покрыт, если каждое его значимое слово есть в выдержке или в её подписи:
названии и заголовках таблицы, заголовке группы строк, шапке страницы или раздела.
Выдержка и подпись берутся со страницы фрагмента дословно: меняются только пробелы
и переносы слов. Числа и единицы в ответ попадают только из этого текста.
"""

import json
import re
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from app.knowledge.text import is_exact, terms

MAX_CHARS = 400
MAX_UNITS = 3
UNIT_CHARS = 220
LABEL_CHARS = 200
MAX_WRAPPED = 5  # строк страницы в одной записи таблицы
# Абзац длиннее — сбой разбора PDF: страница слилась в один фрагмент вместе с подписями чертежей.
MAX_FRAGMENT = 20000

HYPHEN = re.compile(r"(?<=[а-яё])-\s+(?=[а-яё])")
ABBREVIATION = r"(?<!\bсм\.)(?<!\bрис\.)(?<!\bтабл\.)(?<!\bт\.)(?<!\bп\.)(?<!\bпп\.)"
BOUNDARY = re.compile(
    rf"(?<=[.!?]){ABBREVIATION}\s+(?=[А-ЯЁA-Z«(])"  # конец предложения
    r"|(?<=[.!?;:])\s+(?=(?:\d{1,2}[.)]|[−–•-])\s)"  # пункт перечня
    r"|(?<=[\d)])\s+(?=(?:\d{1,2}\.\s+)?[А-ЯЁ][а-яё])"  # строка таблицы: после значения новое название
)
GAP = re.compile(r"(\s+)")
REFERENCE = re.compile(
    r"\b(?:рис(?:ун\w+)?|табл(?:иц\w+)?|раздел\w*|прилож\w+|поз|п)\b\.?\s*"
    r"(?:\d[\d.]*[а-я]?|[а-я](?:\.\d+)?)\b|^\d{1,2}(?:\.\d{1,2})*[.)]?\s",
    re.IGNORECASE,
)
MEASURE = re.compile(
    r"(?<![а-яёa-z])(?:н\s?[·*.∙]?\s?м|кгс|к?па|мпа|мм|см|мкм|об/мин|мин|кг|км|град)(?![а-яёa-z])"
    r"|[°º]\s?[cс]?|%|\d\s?(?:л|в|а|г|с|ч|[оo][сc])(?![а-яёa-z])",
    re.IGNORECASE,
)
SENTENCE_END = (".", "!", "?")
ITEM = re.compile(r"(?:\d{1,2}[.)]|[а-я]\)|[−–•-])\s")
# Служебные слова не считаются лишними между словами вопроса.
LINKS = frozenset(terms("между или либо также"))

Asked = list[frozenset[str]]
Accept = Callable[[str], bool]


@dataclass(frozen=True)
class Excerpt:
    text: str
    own: int  # слов вопроса в самой выдержке, без подписи
    valued: bool  # есть число с единицей измерения
    numeric: bool  # есть число, которое не номер рисунка или пункта
    spread: int  # лишних слов между словами вопроса: чем меньше, тем плотнее совпадение
    size: int
    joined: bool = False  # слова вопроса собраны из нескольких предложений
    bare: bool = False  # заголовок или оглавление без текста под ним
    group: str | None = None  # таблица с группой строк или раздел, чья подпись покрыла вопрос: части одного ответа
    core: str = ""  # совпавшее место без подписей и добранного продолжения
    lead: bool = False  # совпавшее место начинается со слов вопроса: дальше идёт сказанное о них
    noise: int = 0  # слов совпавшего места, которых нет в вопросе


def clean(text: str) -> str:
    return " ".join(HYPHEN.sub("", text).split())


def squeeze(stem: str) -> str:
    """Беглая гласная и мягкий знак перед последней согласной: «гаек» и «гайк», «колец» и «кольц»."""
    return stem[:-2] + stem[-1] if len(stem) >= 4 and stem[-2] in "оеёйь" else stem


def similar(term: str, word: str) -> bool:
    """Основы одного слова: Snowball даёт «клапан» и «клапа», «перегрева» и «перегр», «охлажда» и «охлажден»."""
    if term == word:
        return True
    if is_exact(term) or is_exact(word):
        return False
    if term.startswith("последоват") != word.startswith("последоват"):
        return False  # «после прогрева» не описывает последовательность операции
    for short, long in sorted(
        ((term, word), (squeeze(term), squeeze(word))), key=lambda pair: len(pair[0]) > len(pair[1])
    ):
        if len(short) > len(long):
            short, long = long, short
        if len(short) >= 4 and (long.startswith(short) or (len(short) >= 7 and long.startswith(short[:-1]))):
            return True
    return False


def matched(group: Iterable[str], known: set[str]) -> bool:
    return any(similar(term, word) for term in group for word in known)


def has_value(text: str) -> bool:
    """Число, которое не номер рисунка, таблицы или пункта."""
    return re.search(r"\d", REFERENCE.sub(" ", text)) is not None


def has_unit(text: str) -> bool:
    """Единица измерения не в номере рисунка: «Рисунок 3а» не амперы."""
    return MEASURE.search(REFERENCE.sub(" ", text)) is not None


Marks = list[frozenset[int]]


def marks(asked: Asked, text: str, cache: dict[str, frozenset[int]] | None = None) -> Marks:
    """Для каждого значимого слова текста — номера слов вопроса, которым оно отвечает."""
    cache = {} if cache is None else cache
    result = []
    for word in terms(text):
        if is_exact(word) or word in LINKS:
            continue
        if word not in cache:
            cache[word] = frozenset(index for index, group in enumerate(asked) if matched(group, {word}))
        result.append(cache[word])
    return result


def tightness(found: Marks) -> tuple[int, int]:
    """Сколько слов вопроса есть в тексте и сколько лишних слов в самом коротком отрезке, где они все стоят."""
    present = frozenset().union(*found)
    best = len(found)
    for start, first in enumerate(found):
        if not first:
            continue
        seen: set[int] = set()
        unmatched = 0
        for stop in range(start, min(start + len(present) + best, len(found))):
            seen |= found[stop]
            unmatched += not found[stop]
            if len(seen) == len(present):
                # Одно сокращение покрывает несколько слов, но не устраняет слова между ним и действием.
                best = min(best, max(unmatched, stop - start + 1 - len(present)))
                break
    return len(present), best if present else 0


def chunks(part: str) -> list[str]:
    """Длинный кусок без знаков конца предложения режется по широким пробелам вёрстки, затем по словам."""
    result, current = [], ""
    for piece in GAP.split(part):
        if not piece.strip():
            wide = len(piece) >= 3 and len(current) >= UNIT_CHARS // 2
            if current and (wide or len(current) >= UNIT_CHARS):
                result.append(current)
                current = ""
            elif current:
                current += " "
        else:
            current += piece
    return [*result, current] if current.strip() else result


def units(text: str) -> list[str]:
    """Предложения, пункты перечня и строки таблиц, слитых разбором в один абзац."""
    result: list[str] = []
    carry = ""
    for part in BOUNDARY.split(HYPHEN.sub("", text)):
        part = carry + part.strip()
        carry = ""
        if not part:
            continue
        if len(re.findall(r"[а-яёa-z]{2,}", part, re.IGNORECASE)) < 2 and len(part) < 20:
            carry = part + " "  # номер пункта или маркер приклеивается к следующему куску
            continue
        result += [" ".join(piece.split()) for piece in (chunks(part) if len(part) > UNIT_CHARS * 1.5 else [part])]
    if carry.strip():
        result.append(carry.strip())
    return result


def trim(body: str, asked: Asked) -> str:
    """Кусок, начатый с середины чужой строки слитой таблицы, обрезается до заглавной буквы перед словом вопроса."""
    words = list(re.finditer(r"[^\W\d]+", body))
    first = next(
        (index for index, word in enumerate(words) if any(matched(group, set(terms(word[0]))) for group in asked)), 0
    )
    start = next((words[index].start() for index in range(first, 0, -1) if words[index][0][0].isupper()), 0)
    return f"… {body[start:]}" if start else body


def is_label(text: str) -> bool:
    return (
        len(text) <= LABEL_CHARS
        and not text.endswith(SENTENCE_END)
        and re.search(r"[а-яё]{4,}", text, re.IGNORECASE) is not None
    )


def is_caps(text: str) -> bool:
    letters = [char for char in text if char.isalpha()]
    return len(letters) >= 4 and sum(char.isupper() for char in letters) > 0.7 * len(letters)


def is_group(row: sqlite3.Row) -> bool:
    """Строка-заголовок группы внутри таблицы: одна ячейка, двоеточие в конце или прописные буквы."""
    text = row["text"].strip()
    return len(json.loads(row["cells"])) == 1 and (text.endswith(":") or is_caps(text))


def cut(body: str) -> str:
    return body if len(body) <= MAX_CHARS else body[:MAX_CHARS].rsplit(" ", 1)[0] + " …"


def staged_torque(text: str, asked: Asked) -> Excerpt | None:
    """Вводная фраза называет крепёж, нумерованные проходы дают значения и углы."""
    text = clean(text)
    start = re.search(r"[^.!?:]*\bв (два|три) при[её]ма\.", text, re.I)
    if not start:
        return None
    count = 2 if start[1].lower() == "два" else 3
    steps = re.search(
        r"\b1\s+при[её]м\s*[–—-][^.!?]+\.\s*2\s+при[её]м\s*[–—-][^.!?]+\."
        + (r"\s*3\s+при[её]м\s*[–—-][^.!?]+\." if count == 3 else ""),
        text[start.end():], re.I,
    )
    if not steps or steps.start() > MAX_CHARS:
        return None
    body = start[0].strip() + " … " + steps[0]
    own, spread = tightness(marks(asked, body))
    if own != len(asked) or len(body) > MAX_CHARS or not has_unit(steps[0]):
        return None
    return Excerpt(body, own, True, True, spread, len(body), core=body)


def page_label(row: sqlite3.Row, page: list[sqlite3.Row]) -> str | None:
    """Шапка страницы: короткий первый абзац без точки в конце, например название приложения."""
    first = next((item for item in page if item["kind"] != "heading"), None)
    if first is None or first["evidence_id"] == row["evidence_id"] or first["kind"] != "paragraph":
        return None
    text = clean(first["text"])
    return text if is_label(text) else None


def section_label(row: sqlite3.Row) -> str | None:
    section = clean(row["section"] or "")
    return section if re.search(r"[а-яё]{4,}", section, re.IGNORECASE) else None


def pick_labels(asked: Asked, own: set[str], labels: list[str]) -> list[str] | None:
    """Подписи, которые закрывают слова вопроса, не найденные в выдержке. `None`, если слова остались."""
    missing = [group for group in asked if not matched(group, own)]
    used = []
    for label in labels:
        known = set(terms(label))
        closed = [group for group in missing if matched(group, known)]
        if closed:
            used.append(label)
            missing = [group for group in missing if group not in closed]
    return None if missing else used


def group_excerpt(row: sqlite3.Row, table: list[sqlite3.Row], start: int, asked: Asked) -> Excerpt | None:
    """Группа строк под заголовком, который сам покрывает вопрос: строки группы подряд, как они стоят на странице."""
    group = clean(table[start]["text"])
    present, extra = tightness(marks(asked, group))
    if not asked or present < len(asked):
        return None
    rows = []
    for item in table[start + 1 :]:
        if is_group(item):
            break
        rows.append(item["text"])
    if not rows:
        return None
    caption = clean(row["table_caption"] or "")
    body = cut(clean(" ".join(rows)))
    text = " ".join([*(f"{label}." for label in (caption, group) if label), body])
    return Excerpt(text, present, False, False, extra, len(body), group=f"{caption}|{group}", core=group, lead=True)


def table_excerpt(row: sqlite3.Row, page: list[sqlite3.Row], asked: Asked, strict: bool) -> Excerpt | None:
    table = [item for item in page if item["kind"] == "table_row" and item["table_caption"] == row["table_caption"]]
    headers = list(json.loads(row["headers"]))
    cells = json.loads(row["cells"])
    position = next(index for index, item in enumerate(table) if item["evidence_id"] == row["evidence_id"])
    above = next((index for index in range(position, -1, -1) if is_group(table[index])), None)
    whole = group_excerpt(row, table, above, asked) if above is not None else None
    if whole or is_group(row):
        return whole
    continued = 0
    if headers and row["continued_from_page"] is None:
        # Вторая строка шапки, которую разбор принял за строку таблицы: «затяжки, Н·м (кгс·м)».
        for item in table:
            text = item["text"].strip()
            if len(json.loads(item["cells"])) != 1 or has_value(text) or not (text[:1].islower() or has_unit(text)):
                break
            headers[-1] = f"{headers[-1]} {text}"
            continued += 1
    if position < continued:
        return None
    group = next((clean(item["text"]) for item in reversed(table[continued:position]) if is_group(item)), None)
    single = cells_excerpt(row, page, asked, strict, headers, cells, None, group)
    if single is not None:
        return single
    # Строка сама вопрос не покрыла: возможно, её ячейку вёрстка разбила на несколько строк.
    wrapped = wrapped_row(table, position, continued)
    if len(wrapped) < 2:
        return None
    merged = [cell for item in wrapped for cell in json.loads(item["cells"])]
    joined = clean(" ".join(item["text"] for item in wrapped))
    return cells_excerpt(row, page, asked, strict, headers, merged, joined, group)


def wrapped_row(table: list[sqlite3.Row], position: int, first: int) -> list[sqlite3.Row]:
    """Строки одной записи таблицы, чью ячейку вёрстка перенесла на следующие строки: «Болты крепления … /
    крышки опоры … / вала». Запись начинается с прописной буквы, перенос — со строчной."""

    def carried(item: sqlite3.Row) -> bool:
        return item["text"].strip()[:1].islower() and not is_group(item)

    start = position
    while start > first and carried(table[start]) and position - start < MAX_WRAPPED:
        start -= 1
    if is_group(table[start]):
        start += 1
    stop = position + 1
    while stop < len(table) and carried(table[stop]) and stop - start < MAX_WRAPPED:
        stop += 1
    return table[start:stop]


def cells_excerpt(
    row: sqlite3.Row,
    page: list[sqlite3.Row],
    asked: Asked,
    strict: bool,
    headers: list[str],
    cells: list[str],
    whole: str | None,
    group: str | None,
) -> Excerpt | None:
    """Выдержка из ячеек одной записи таблицы. `whole` — текст записи, собранной из нескольких строк страницы."""
    found = marks(asked, " ".join(cells))
    in_cells, extra = tightness(found)
    if asked and not in_cells:
        return None  # заголовки столбцов без предмета вопроса в самой строке ответа не дают
    paired = whole is None and len(cells) == len(headers)
    body = whole or clean(
        "; ".join(f"{head}: {cell}" for head, cell in zip(headers, cells, strict=True)) if paired else " — ".join(cells)
    )
    heads = "" if paired else clean(" ".join(headers))
    caption = clean(row["table_caption"] or "")
    top = page_label(row, page)
    own = set(terms(body))
    used = pick_labels(asked, own, [label for label in (heads, group, caption, top, section_label(row)) if label])
    if used is None:
        if strict:
            return None
        used = []
    if heads and has_unit(heads) and not has_unit(body):
        used.append(heads)
    shown = [label for label in (top, caption, heads, group) if label and (label in used or label in (caption, group))]
    text = " ".join([*(label if label.endswith((".", ":")) else f"{label}." for label in shown), body])
    numeric = has_value(" ".join(cells))
    return Excerpt(
        text,
        sum(matched(item, own) for item in asked),
        numeric and has_unit(text),
        numeric,
        extra,
        len(body),
        group=f"{caption}|{group or ''}",
        core=body,
        lead=any(found[:2]),
        noise=sum(not mark for mark in found),
    )


def paragraph_excerpt(
    row: sqlite3.Row, page: list[sqlite3.Row], asked: Asked, accept: Accept | None, strict: bool, tail: str | None
) -> Excerpt | None:
    if len(row["text"]) > MAX_FRAGMENT:
        return None
    parts = units(row["text"])
    cache: dict[str, frozenset[int]] = {}
    found = [marks(asked, part, cache) for part in parts]
    best: tuple[tuple[int, int, int, bool, int], int, int] | None = None
    for start in range(len(parts)):
        for stop in range(start + 1, min(start + MAX_UNITS, len(parts)) + 1):
            size = sum(len(part) for part in parts[start:stop]) + stop - start - 1
            if size > MAX_CHARS and stop > start + 1:
                break
            if accept and not accept(" ".join(parts[start:stop])):
                continue
            present, extra = tightness([mark for unit in found[start:stop] for mark in unit])
            # При одинаковой полноте «снять насос ГУР» точнее, чем «снять муфту насоса ГУР».
            direct = any(0 in a and 1 in b for a, b in zip(found[start], found[start][1:]))
            key = (-present, extra, stop - start, not direct, size)
            if best is None or key < best[0]:
                best = (key, start, stop)
    if best is None or (best[0][0] == 0 and asked):
        return None
    (present, extra, *_), start, stop = best
    joined = stop - start > 1
    core = " ".join(parts[start:stop])
    if core[:1].islower():
        core = trim(core, asked)
    inside = marks(asked, core, cache)
    opens = any(inside[:2])
    bare = is_caps(core) or (len(parts) == 1 and is_label(core))
    # Перечень после двоеточия идёт за совпавшим местом всегда. Шаги (`steps`) добираются подряд, причины (`open`) —
    # пока текст не закрыт точкой, начат со слов вопроса или продолжен пунктом перечня.
    body = core
    while stop < len(parts) and len(body) + len(parts[stop]) + 1 <= MAX_CHARS:
        closed = parts[stop - 1].endswith(SENTENCE_END) and not opens and not ITEM.match(parts[stop])
        if not (parts[stop - 1].endswith(":") or tail == "steps" or (tail == "open" and not closed)):
            break
        body = f"{body} {parts[stop]}"
        stop += 1
    body = cut(body)
    own = set(terms(body))
    # Шапка таблицы, слитой в абзац: ближайший кусок выше с единицей измерения и без чисел.
    head = next(
        (part for part in reversed(parts[:start]) if is_label(part) and has_unit(part) and not has_value(part)), None
    )
    lead = parts[0] if start > 0 and is_label(parts[0]) else None
    labels = [label for label in (head, lead, page_label(row, page), section_label(row)) if label]
    used = pick_labels(asked, own, list(dict.fromkeys(labels)))
    if used is None:
        if strict:
            return None
        used = []
    numeric = has_value(body)
    if head and head not in used and numeric and not has_unit(body):
        used.insert(0, head)
    text = " — ".join([*used, body])
    section = section_label(row)
    return Excerpt(
        text,
        -present,
        numeric and has_unit(text),
        numeric,
        extra,
        len(body),
        joined,
        bare,
        section if section in used else None,
        core,
        opens,
        sum(not mark for mark in inside),
    )


def excerpt(
    row: sqlite3.Row,
    page: list[sqlite3.Row],
    asked: Asked,
    accept: Accept | None = None,
    strict: bool = True,
    tail: str | None = None,
) -> Excerpt | None:
    """Выдержка, которая вместе с подписью покрывает все слова вопроса. При `strict=False` — лучшая из возможных.

    `accept` отбирает выдержки по тексту, `tail` добирает текст после совпавшего места: шаги или причины.
    """
    if row["kind"] == "table_row":
        found = table_excerpt(row, page, asked, strict)
        return None if found and accept and not accept(found.text) else found
    return paragraph_excerpt(row, page, asked, accept, strict, tail)
