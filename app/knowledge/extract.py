"""Разбор текстового PDF на фрагменты: абзацы, заголовки и строки таблиц.

Разбор рассчитан на PDF с текстовым слоем. Сканы требуют OCR до импорта.
Страницу, которую основной извлекатель не прочитал, читает запасной: pypdf в
режиме layout пропускает или разваливает повёрнутый текст, `pdftotext -layout` его читает.
Каждый фрагмент хранит физическую страницу (с 1) и печатную метку отдельно.
Строка таблицы хранится вместе с подписью и заголовками столбцов. Строки
продолжения таблицы на следующей странице получают ссылку на страницу начала.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader

PRINTED_LABEL = re.compile(r"^(?:[0-9]{1,4}|[IVXLC]{1,6}|[0-9]{1,3}[-–][0-9]{1,3})$")
TABLE_START = re.compile(r"^Таблица\s+(?P<number>[0-9]+(?:\.[0-9]+)?)\.?\s*(?P<title>.*)$")
TABLE_CONTINUATION = re.compile(r"^Продолжение\s+табл(?:ицы|\.)\s*(?P<number>[0-9]+(?:\.[0-9]+)?)\.?\s*$")
HEADING = re.compile(r"^(?:[0-9]+(?:\.[0-9]+)*\.?\s+\S.*|Содержание|Введение|Приложение.*)$")
COLUMN_GAP = re.compile(r"\s{3,}")
CELL = re.compile(r"\S+(?:\s{1,2}\S+)*")
TOC_LEADER = re.compile(r"\.{4,}\s*\S+$")
PART_CODE = re.compile(r"\b[0-9]{3,4}\.[0-9]{6,7}(?:-[0-9]{2})?\b")
LETTER = re.compile(r"[^\W\d_]")
NUMERIC_CELL = re.compile(r"[(±+–−-]?\s?[0-9]")
LONG_WORD = re.compile(r"[а-яё]{4,}")
EXTRACTORS = ("pypdf", "pdftotext")
# pypdf, не сумев разложить повёрнутую страницу, растягивает строку на тысячи пробелов.
MAX_LINE_WIDTH = 400


@dataclass
class Fragment:
    kind: str  # heading | toc | paragraph | table_row
    pdf_page: int
    printed_page: str | None
    ordinal: int
    text: str
    section: str | None = None
    table_caption: str | None = None
    headers: list[str] = field(default_factory=list)
    cells: list[str] = field(default_factory=list)
    continued_from_page: int | None = None
    source: str = "text"  # text | ocr
    flags: list[str] = field(default_factory=list)
    raw_lines: list[str] = field(default_factory=list, repr=False)

    @property
    def codes(self) -> list[str]:
        return sorted(set(PART_CODE.findall(self.text)))

    def search_text(self) -> str:
        """Текст для индекса: строка таблицы вместе с подписью и заголовками."""
        if self.kind != "table_row":
            return self.text
        pairs = "; ".join(f"{head}: {cell}" for head, cell in zip(self.headers, self.cells, strict=False) if cell)
        return f"{self.table_caption}. {pairs}"


@dataclass
class _Table:
    number: str
    caption: str
    headers: list[str]
    start_page: int
    starts: list[int] = field(default_factory=list)


SUSPECT_DIGIT = re.compile(r"(?<=[0-9])[OoОоlIЗзSsБб]|[OoОоlIЗзSsБб](?=[0-9])")
DECIMAL_POINT = re.compile(r"(?<![0-9.])[0-9]+\.[0-9]{1,3}(?![0-9.])")
MIN_CONFIDENCE = 0.9


def ocr_flags(fragment: Fragment, confidence: float) -> list[str]:
    """Признаки, по которым число из OCR нельзя выдавать без сверки."""
    flags = []
    if confidence < MIN_CONFIDENCE:
        flags.append(f"низкая уверенность OCR {confidence:.2f}")
    values = fragment.cells or [fragment.text]
    if any(SUSPECT_DIGIT.search(value) for value in values):
        flags.append("буква рядом с цифрой")
    if any(DECIMAL_POINT.search(PART_CODE.sub(" ", value)) for value in values):
        flags.append("точка вместо запятой в числе")
    return flags


def load_ocr(path: Path | None) -> dict[int, list[tuple[str, float]]]:
    """Файл результата OCR: {pages: [{pdf_page, lines: [{text, confidence}]}]}."""
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        page["pdf_page"]: [(line["text"], float(line.get("confidence", 1.0))) for line in page["lines"]]
        for page in data["pages"]
    }


@dataclass
class Extraction:
    fragments: list[Fragment]
    page_count: int
    fallback_pages: list[int] = field(default_factory=list)

    @property
    def empty_pages(self) -> list[int]:
        """Страницы, с которых в базу не попал ни один фрагмент."""
        filled = {fragment.pdf_page for fragment in self.fragments}
        return [page for page in range(1, self.page_count + 1) if page not in filled]


def _lines(text: str) -> list[str]:
    return [line.rstrip() for line in text.splitlines()]


def _has_text(lines: list[str]) -> bool:
    """На странице есть что-то кроме печатного номера."""
    return any(line.strip() and not PRINTED_LABEL.match(line.strip()) for line in lines)


def _letters(lines: list[str]) -> int:
    return sum(len(LETTER.findall(line)) for line in lines)


def _lost(lines: list[str], reserve: list[str]) -> bool:
    """Запасной извлекатель прочитал страницу, а основной нет: пусто, строки развалились или букв вдвое меньше."""
    if not _has_text(reserve):
        return False
    return not _has_text(lines) or max(map(len, lines)) > MAX_LINE_WIDTH or _letters(lines) * 2 < _letters(reserve)


def pdftotext_lines(path: Path) -> list[list[str]] | None:
    """Строки всех страниц через `pdftotext -layout` из poppler-utils. None, если программы нет или она не справилась."""
    program = shutil.which("pdftotext")
    if program is None:
        return None
    try:
        output = subprocess.run(
            [program, "-layout", "-enc", "UTF-8", str(path), "-"], capture_output=True, check=True, timeout=300
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return [_lines(text) for text in output.decode("utf-8", "replace").split("\f")[:-1]]


def read_pages(path: Path, extractor: str = "pypdf") -> tuple[list[list[str]], list[int]]:
    """Строки всех страниц и номера страниц, прочитанных запасным извлекателем."""
    if extractor not in EXTRACTORS:
        raise ValueError(f"Неизвестный извлекатель {extractor!r}")
    reader = PdfReader(path)
    count = len(reader.pages)

    def with_pypdf(number: int) -> list[str]:
        return _lines(reader.pages[number - 1].extract_text(extraction_mode="layout") or "")

    by_pdftotext = pdftotext_lines(path)
    if by_pdftotext is None or len(by_pdftotext) != count:
        by_pdftotext = [[] for _ in range(count)]
    pages: list[list[str]] = []
    fallback: list[int] = []
    for number, other in enumerate(by_pdftotext, start=1):
        if extractor == "pypdf":
            lines, reserve = with_pypdf(number), other
        else:
            lines, reserve = other, [] if _has_text(other) else with_pypdf(number)
        if _lost(lines, reserve):
            lines = reserve
            fallback.append(number)
        pages.append(lines)
    return pages, fallback


def page_lines(path: Path, extractor: str = "pypdf") -> list[list[str]]:
    return read_pages(path, extractor)[0]


def _running_lines(pages: list[list[str]]) -> set[str]:
    """Колонтитулы: одинаковые первые строки на большинстве страниц."""
    if len(pages) < 3:
        return set()
    counts = Counter(next((_norm(line) for line in lines if line.strip()), "") for lines in pages)
    return {line for line, count in counts.items() if line and count * 2 > len(pages)}


def _norm(line: str) -> str:
    return " ".join(line.split())


def _printed_label(lines: list[str]) -> str | None:
    tail = [line.strip() for line in lines if line.strip()]
    if tail and PRINTED_LABEL.match(tail[-1]):
        return tail[-1]
    return None


def _blocks(lines: list[str]) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if line.strip():
            current.append(line)
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def _columns(line: str) -> list[str]:
    return [part.strip() for part in COLUMN_GAP.split(line.strip()) if part.strip()]


LIST_ITEM = re.compile(r"^\s*(?:[0-9]+(?:\.[0-9]+)*[.)]\s|[а-яa-z]\)\s|[•–—-]\s)")
SENTENCE_END = re.compile(r"(?<=[.;:!?])\s+(?=[А-ЯA-Z0-9«(])")
MAX_PARAGRAPH = 600
DASH_START = re.compile(r"^\s*[–—-]\s")
# Пункт перечня с тире идёт после строки, законченной знаком; иначе тире — продолжение фразы («… вала – 45 Н·м»).
ITEM_END = re.compile(r"[.;:!?]\s*$")
# Строка с числом и единицей («350 кПа при 2000 об/мин») — норматив, а не заголовок раздела.
VALUE_LINE = re.compile(r"^[0-9]+(?:[.,][0-9]+)?(?:\s*[–—-]\s*[0-9]+(?:[.,][0-9]+)?)?\s+(?:кПа|МПа|Н·м|Нм|кгс|мм|об/мин|°|бар|л\b|г\b|кг\b|В\b|А\b|%)", re.IGNORECASE)


def _positioned(line: str) -> list[tuple[int, str]]:
    """Ячейки строки с позицией начала: слова через 1–2 пробела — одна ячейка."""
    return [(match.start(), match.group(0)) for match in CELL.finditer(line)]


def _column_of(start: int, starts: list[int]) -> int:
    """Колонка ячейки по позиции начала.

    Значение шире заголовка начинается левее него («190–210» под «Н·м»), поэтому
    ячейка относится к колонке, если начинается не дальше чем на треть ширины
    предыдущей колонки (но не больше 6 знаков) левее её заголовка.
    """
    column = 0
    for index in range(1, len(starts)):
        slack = max(2, min(6, (starts[index] - starts[index - 1]) // 3))
        if start + slack >= starts[index]:
            column = index
    return column


def _header_continuation(
    line: str, header_line: str, header: list[tuple[int, str]], starts: list[int]
) -> list[tuple[int, str]] | None:
    """Строка под заголовком таблицы, которая его продолжает: куда дописать каждую её часть.

    Два признака, достаточно одного. Строка без цифр начинается не в первой колонке
    («Н·м (кгс·м)» под «Момент затяжки,»). Или она начинается правее левого края
    заголовка, все её части со строчной буквы и их не больше, чем колонок («затяжки,
    Н·м» под «Момент»): тогда часть уходит в колонку с ближайшей серединой.
    """
    cells = _positioned(line)
    if not cells or any(char.isdigit() for char in line):
        return None
    if _column_of(cells[0][0], starts) != 0:
        return [(_column_of(start, starts), text) for start, text in cells]
    indent = len(header_line) - len(header_line.lstrip())
    if len(cells) <= len(header) and cells[0][0] > indent and all(text[0].islower() for _, text in cells):
        centres = [start + len(text) / 2 for start, text in header]
        return [
            (min(range(len(centres)), key=lambda index: abs(centres[index] - (start + len(text) / 2))), text)
            for start, text in cells
        ]
    return None


def parse_table(lines: list[str], known: _Table | None = None) -> tuple[list[str], list[int], list[list[str]]]:
    """Заголовки, позиции колонок и строки таблицы из строк после подписи."""
    names, starts, rows, _ = parse_table_lines(lines, known)
    return names, starts, rows


def parse_table_lines(
    lines: list[str], known: _Table | None = None
) -> tuple[list[str], list[int], list[list[str]], list[list[str]]]:
    """То же, что parse_table, и для каждой строки таблицы её исходные строки текста.

    - Строки сразу после заголовка без цифр и с пустой первой колонкой — продолжение
      заголовка (например, единица «Н·м» под «Момент затяжки»).
    - Строка с одной ячейкой — перенос текста предыдущей строки в той же колонке.
    - Строка с пустой первой колонкой после строки данных — перенос в остальных колонках.
    """
    header = _positioned(lines[0])
    names = [text for _, text in header]
    starts = [start for start, _ in header]
    body = lines[1:]
    if known is not None:
        # Заголовок на продолжении либо повторён (тогда его ячейки начинают известные заголовки),
        # либо опущен. Любая другая первая строка — уже данные, даже если в ней нет цифр.
        repeated = len(names) == len(known.headers) and all(
            head.startswith(name) for head, name in zip(known.headers, names, strict=True)
        )
        if repeated:
            while body and not any(char.isdigit() for char in body[0]):
                cells = _positioned(body[0])
                if not cells or _column_of(cells[0][0], starts) == 0:
                    break
                body = body[1:]
        else:
            body = lines
        names, starts = list(known.headers), list(known.starts or starts)
    else:
        while body:
            placed = _header_continuation(body[0], lines[0], header, starts)
            if placed is None:
                break
            for column, text in placed:
                names[column] = f"{names[column]} {text}"
            body = body[1:]
    rows: list[list[str]] = []
    sources: list[list[str]] = []
    for line in body:
        cells = _positioned(line)
        if not cells:
            continue
        placed = [(_column_of(start, starts), text) for start, text in cells]
        # Перенос: одна ячейка, пустая первая колонка или строка без чисел под строкой с числами,
        # где пусто в колонке, которая у предыдущей строки заполнена числом.
        numeric_gap = (
            rows
            and not any(char.isdigit() for char in line)
            and any(
                any(char.isdigit() for char in rows[-1][column]) and column not in {col for col, _ in placed}
                for column in range(len(starts))
            )
        )
        wraps_previous = rows and len(starts) > 1 and (len(placed) == 1 or placed[0][0] > 0 or numeric_gap)
        if wraps_previous:
            for column, text in placed:
                rows[-1][column] = f"{rows[-1][column]} {text}".strip()
            sources[-1].append(line)
            continue
        row = [""] * len(starts)
        for column, text in placed:
            row[column] = f"{row[column]} {text}".strip()
        rows.append(row)
        sources.append([line])
    return names, starts, rows, sources


def split_paragraph(block: list[str]) -> list[str]:
    """Делит блок строк без пустых строк на пункты списка, длинные пункты — по предложениям."""
    items: list[list[str]] = []
    for line in block:
        dash_wrap = bool(items) and DASH_START.match(line) and not ITEM_END.search(items[-1][-1])
        if not items or (LIST_ITEM.match(line) and not dash_wrap):
            items.append([line.strip()])
        else:
            items[-1].append(line.strip())
    result = []
    for item in items:
        text = " ".join(item)
        if len(text) <= MAX_PARAGRAPH:
            result.append(text)
            continue
        chunk = ""
        for sentence in SENTENCE_END.split(text):
            if chunk and len(chunk) + len(sentence) + 1 > MAX_PARAGRAPH:
                result.append(chunk)
                chunk = sentence
            else:
                chunk = f"{chunk} {sentence}".strip()
        if chunk:
            result.append(chunk)
    return result


def _header(lines: list[str]) -> tuple[list[str], int]:
    """Заголовки столбцов и число занятых ими строк.

    Заголовок продолжается строкой без цифр, которая начинается правее и со строчной
    буквы: «Момент» и ниже «затяжки, Н·м (кгс·м)». Её части уходят в ближайший столбец.
    """
    cells = [[(found.start() + found.end()) / 2, found.group()] for found in CELL.finditer(lines[0])]
    used = 1
    for line in lines[1:]:
        more = list(CELL.finditer(line))
        if (
            not more
            or len(more) > len(cells)
            or more[0].start() <= len(lines[0]) - len(lines[0].lstrip())
            or any(not found.group()[0].islower() or re.search(r"[0-9]", found.group()) for found in more)
        ):
            break
        for found in more:
            nearest = min(cells, key=lambda cell: abs(cell[0] - (found.start() + found.end()) / 2))
            nearest[1] += " " + found.group()
        used += 1
    return [text for _, text in cells], used


def _numeric_row(line: str) -> bool:
    cells = _columns(line)
    return len(cells) >= 2 and bool(NUMERIC_CELL.match(cells[-1])) and not LONG_WORD.search(cells[-1])


def _parameter_rows(block: list[str]) -> list[list[str]]:
    """Таблица параметров без подписи «Таблица N» делится на параметры, обычный абзац остаётся целым.

    Параметр начинается с прописной буквы у левого края блока. Строки продолжения,
    подпункты и значения идут за ним и остаются в его группе.
    """
    if sum(map(_numeric_row, block)) < 3:
        return [block]
    margin = min(len(line) - len(line.lstrip()) for line in block)
    groups: list[list[str]] = []
    for line in block:
        text = line.lstrip()
        if groups and not (len(line) - len(text) <= margin + 1 and text[0].isupper()):
            groups[-1].append(line)
        else:
            groups.append([line])
    return groups


def extract_fragments(path: Path, ocr_path: Path | None = None, extractor: str = "pypdf") -> list[Fragment]:
    return extract_document(path, extractor, ocr_path).fragments


def extract_document(path: Path, extractor: str = "pypdf", ocr_path: Path | None = None) -> Extraction:
    pages, fallback_pages = read_pages(path, extractor)
    ocr = load_ocr(ocr_path)
    confidence: dict[int, dict[str, float]] = {}
    for number, recognized in ocr.items():
        if 1 <= number <= len(pages) and not any(line.strip() for line in pages[number - 1]):
            pages[number - 1] = [text for text, _ in recognized]
            worst: dict[str, float] = {}
            for text, value in recognized:
                worst[_norm(text)] = min(value, worst.get(_norm(text), 1.0))
            confidence[number] = worst
    running = _running_lines(pages)
    fragments: list[Fragment] = []
    tables: dict[str, _Table] = {}
    section: str | None = None
    for pdf_page, lines in enumerate(pages, start=1):
        printed = _printed_label(lines)
        content = [line for line in lines if _norm(line) not in running]
        filled = [index for index, line in enumerate(content) if line.strip()]
        if filled and content[filled[-1]].strip() == printed:
            content = content[: filled[-1]]
        page_fragments: list[Fragment] = []
        in_table = False
        for block in _blocks(content):
            first = block[0].strip()
            start = TABLE_START.match(first)
            continuation = TABLE_CONTINUATION.match(first)
            if (start or continuation) and len(block) >= 2:
                known = tables.get(continuation["number"]) if continuation else None
                headers, starts, rows, sources = parse_table_lines(block[1:], known)
                if start:
                    table = _Table(start["number"], first, headers, pdf_page, starts)
                    tables[table.number] = table
                    continued_from = None
                else:
                    table = known or _Table(continuation["number"], first, headers, pdf_page, starts)
                    continued_from = table.start_page if known else None
                for cells, source in zip(rows, sources, strict=True):
                    page_fragments.append(
                        Fragment(
                            "table_row",
                            pdf_page,
                            printed,
                            0,
                            " ".join(cell for cell in cells if cell),
                            section=section,
                            table_caption=table.caption,
                            headers=table.headers,
                            cells=cells,
                            continued_from_page=continued_from,
                            raw_lines=source,
                        )
                    )
                in_table = True
                continue
            text = " ".join(line.strip() for line in block)
            if len(block) == 1 and len(text) <= 80 and not text.endswith(".") and HEADING.match(text) and not TOC_LEADER.search(text) and not VALUE_LINE.match(text):
                section = text
                page_fragments.append(Fragment("heading", pdf_page, printed, 0, text, section=section, raw_lines=block))
                continue
            if all(TOC_LEADER.search(line.strip()) for line in block):
                page_fragments.append(Fragment("toc", pdf_page, printed, 0, text, section=section, raw_lines=block))
                continue
            # Блок сразу после строк таблицы и продолжение, начатое повтором заголовка столбцов, — тоже строки
            # таблицы: их не делим, иначе строки без заголовка поднимаются в выдаче выше страниц с ответом.
            last = list(tables.values())[-1] if tables else None
            repeats_header = bool(last) and last.headers in (_header(block)[0], [cell for _, cell in _positioned(block[0])])
            in_table = in_table or repeats_header
            groups = [block] if in_table else _parameter_rows(block)
            for rows in groups:
                # Таблица параметров без подписи уже разделена по параметрам. Обычный абзац делится
                # на пункты списка и предложения, чтобы утверждение не было размером со страницу.
                whole = in_table or len(groups) > 1
                parts = [" ".join(line.strip() for line in rows)] if whole else split_paragraph(rows)
                for part in parts:
                    page_fragments.append(
                        Fragment("paragraph", pdf_page, printed, 0, part, section=section, raw_lines=rows)
                    )
        for ordinal, fragment in enumerate(page_fragments, start=1):
            fragment.ordinal = ordinal
            if pdf_page in confidence:
                fragment.source = "ocr"
                score = min((confidence[pdf_page].get(_norm(line), 1.0) for line in fragment.raw_lines), default=1.0)
                fragment.flags = ocr_flags(fragment, score)
        fragments.extend(page_fragments)
    return Extraction(fragments, len(pages), fallback_pages)
