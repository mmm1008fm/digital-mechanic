"""Разбор текстового PDF на фрагменты: абзацы, заголовки и строки таблиц.

Разбор рассчитан на PDF с текстовым слоем. Сканы требуют OCR до импорта.
Каждый фрагмент хранит физическую страницу (с 1) и печатную метку отдельно.
Строка таблицы хранится вместе с подписью и заголовками столбцов. Строки
продолжения таблицы на следующей странице получают ссылку на страницу начала.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader

PRINTED_LABEL = re.compile(r"^(?:[0-9]{1,4}|[IVXLC]{1,6}|[0-9]{1,3}[-–][0-9]{1,3})$")
TABLE_START = re.compile(r"^Таблица\s+(?P<number>[0-9]+(?:\.[0-9]+)?)\.?\s*(?P<title>.*)$")
TABLE_CONTINUATION = re.compile(r"^Продолжение\s+табл(?:ицы|\.)\s*(?P<number>[0-9]+(?:\.[0-9]+)?)\.?\s*$")
HEADING = re.compile(r"^(?:[0-9]+(?:\.[0-9]+)*\.?\s+\S.*|Содержание|Введение|Приложение.*)$")
COLUMN_GAP = re.compile(r"\s{3,}")
TOC_LEADER = re.compile(r"\.{4,}\s*\S+$")
PART_CODE = re.compile(r"\b[0-9]{3,4}\.[0-9]{6,7}(?:-[0-9]{2})?\b")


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
        pairs = "; ".join(f"{head}: {cell}" for head, cell in zip(self.headers, self.cells, strict=False))
        return f"{self.table_caption}. {pairs}"


@dataclass
class _Table:
    number: str
    caption: str
    headers: list[str]
    start_page: int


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


def page_lines(path: Path) -> list[list[str]]:
    reader = PdfReader(path)
    return [
        [line.rstrip() for line in (page.extract_text(extraction_mode="layout") or "").splitlines()]
        for page in reader.pages
    ]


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


def extract_fragments(path: Path, ocr_path: Path | None = None) -> list[Fragment]:
    pages = page_lines(path)
    ocr = load_ocr(ocr_path)
    confidence: dict[int, dict[str, float]] = {}
    for number, recognized in ocr.items():
        if 1 <= number <= len(pages) and not any(line.strip() for line in pages[number - 1]):
            pages[number - 1] = [text for text, _ in recognized]
            confidence[number] = {_norm(text): value for text, value in recognized}
    running = _running_lines(pages)
    fragments: list[Fragment] = []
    tables: dict[str, _Table] = {}
    section: str | None = None
    for pdf_page, lines in enumerate(pages, start=1):
        printed = _printed_label(lines)
        content = [line for line in lines if _norm(line) not in running]
        if printed is not None:
            last = max(index for index, line in enumerate(content) if line.strip())
            content = content[:last]
        page_fragments: list[Fragment] = []

        for block in _blocks(content):
            first = block[0].strip()
            start = TABLE_START.match(first)
            continuation = TABLE_CONTINUATION.match(first)
            if (start or continuation) and len(block) >= 2:
                header_cells = _columns(block[1])
                if start:
                    table = _Table(start["number"], first, header_cells, pdf_page)
                    tables[table.number] = table
                    continued_from = None
                else:
                    known = tables.get(continuation["number"])
                    table = known or _Table(continuation["number"], first, header_cells, pdf_page)
                    continued_from = table.start_page if known else None
                rows = block[2:] if header_cells == table.headers else block[1:]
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
                            raw_lines=[row],
                        )
                    )
                continue
            text = " ".join(line.strip() for line in block)
            if len(block) == 1 and len(text) <= 80 and not text.endswith(".") and HEADING.match(text) and not TOC_LEADER.search(text):
                section = text
                page_fragments.append(Fragment("heading", pdf_page, printed, 0, text, section=section, raw_lines=block))
            else:
                page_fragments.append(
                    Fragment("paragraph", pdf_page, printed, 0, text, section=section, raw_lines=block)
                )
        for ordinal, fragment in enumerate(page_fragments, start=1):
            fragment.ordinal = ordinal
            if pdf_page in confidence:
                fragment.source = "ocr"
                score = min((confidence[pdf_page].get(_norm(line), 1.0) for line in fragment.raw_lines), default=1.0)
                fragment.flags = ocr_flags(fragment, score)
        fragments.extend(page_fragments)
    return fragments
