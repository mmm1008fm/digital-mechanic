"""Разбор текстового PDF на фрагменты: абзацы, заголовки и строки таблиц.

Разбор рассчитан на PDF с текстовым слоем. Сканы требуют OCR до импорта.
Страницу, которую основной извлекатель не прочитал, читает запасной: pypdf в
режиме layout пропускает или разваливает повёрнутый текст, `pdftotext -layout` его читает.
Каждый фрагмент хранит физическую страницу (с 1) и печатную метку отдельно.
Строка таблицы хранится вместе с подписью и заголовками столбцов. Строки
продолжения таблицы на следующей странице получают ссылку на страницу начала.
"""

from __future__ import annotations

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
    kind: str  # heading | paragraph | table_row
    pdf_page: int
    printed_page: str | None
    ordinal: int
    text: str
    section: str | None = None
    table_caption: str | None = None
    headers: list[str] = field(default_factory=list)
    cells: list[str] = field(default_factory=list)
    continued_from_page: int | None = None

    @property
    def codes(self) -> list[str]:
        return sorted(set(PART_CODE.findall(self.text)))

    def search_text(self) -> str:
        """Текст для индекса: строка таблицы вместе с подписью и заголовками."""
        if self.kind != "table_row":
            return self.text
        pairs = "; ".join(f"{head}: {cell}" for head, cell in zip(self.headers, self.cells, strict=False))
        return f"{self.table_caption}. {pairs}"


@dataclass
class _Table:
    number: str
    caption: str
    headers: list[str]
    start_page: int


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


def extract_fragments(path: Path, extractor: str = "pypdf") -> list[Fragment]:
    return extract_document(path, extractor).fragments


def extract_document(path: Path, extractor: str = "pypdf") -> Extraction:
    pages, fallback_pages = read_pages(path, extractor)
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
                header_cells, header_lines = _header(block[1:])
                if start:
                    table = _Table(start["number"], first, header_cells, pdf_page)
                    tables[table.number] = table
                    continued_from = None
                else:
                    known = tables.get(continuation["number"])
                    table = known or _Table(continuation["number"], first, header_cells, pdf_page)
                    continued_from = table.start_page if known else None
                rows = block[1 + header_lines :] if header_cells == table.headers else block[1:]
                for row in rows:
                    cells = _columns(row)
                    page_fragments.append(
                        Fragment(
                            "table_row",
                            pdf_page,
                            printed,
                            0,
                            " ".join(cells),
                            section=section,
                            table_caption=table.caption,
                            headers=table.headers,
                            cells=cells,
                            continued_from_page=continued_from,
                        )
                    )
                in_table = True
                continue
            text = " ".join(line.strip() for line in block)
            if len(block) == 1 and len(text) <= 80 and not text.endswith(".") and HEADING.match(text) and not TOC_LEADER.search(text):
                section = text
                page_fragments.append(Fragment("heading", pdf_page, printed, 0, text, section=section))
                continue
            last = list(tables.values())[-1] if tables else None
            in_table = in_table or bool(last and _header(block)[0] == last.headers)
            for rows in [block] if in_table else _parameter_rows(block):
                text = " ".join(line.strip() for line in rows)
                page_fragments.append(Fragment("paragraph", pdf_page, printed, 0, text, section=section))
        for ordinal, fragment in enumerate(page_fragments, start=1):
            fragment.ordinal = ordinal
        fragments.extend(page_fragments)
    return Extraction(fragments, len(pages), fallback_pages)
