"""Учебный скан без текстового слоя и файл результата OCR к нему.

Страницы — картинки, текста в PDF нет. Рядом лежит
`demo-scan-a--demo-1.ocr.json` в формате, который принимает импорт:
строки страницы с уверенностью распознавания. В него намеренно внесены
типичные ошибки OCR: буква вместо цифры, точка вместо запятой, низкая
уверенность строки. Все данные вымышлены.

Вызывается из `build_demo_pdfs`.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

DOCUMENT_ID = "demo-scan-a"
REVISION = "demo-1"
TITLE = "Бюллетень по системе охлаждения УЧ-ДВС-А (скан)"
MODEL = "УЧ-ДВС-А"
FILENAME = f"{DOCUMENT_ID}--{REVISION}.pdf"
OCR_FILENAME = f"{DOCUMENT_ID}--{REVISION}.ocr.json"
HEADERS = ["Параметр", "Значение", "Ед.", "Условие"]
WIDTHS = [34, 14, 6, 0]  # ширина колонок в символах для строки OCR

# Истинный текст страниц: (текст или строка таблицы, ошибка OCR или None, уверенность строки).
PAGES = [
    {
        "printed": "1",
        "lines": [
            ("Бюллетень 7. Система охлаждения", None, 0.98),
            ("", None, 1.0),
            ("Таблица 7. Давление открытия клапанов пробки радиатора", None, 0.97),
            (HEADERS, None, 0.96),
            (["Впускной клапан пробки", "0,01–0,02", "МПа", "на холодном двигателе"],
             ["Впускной клапан пробки", "0,0l–0,02", "МПа", "на холодном двигателе"], 0.95),
            (["Выпускной клапан пробки", "0,10–0,13", "МПа", "при 90 °C"], None, 0.96),
        ],
    },
    {
        "printed": "2",
        "lines": [
            ("Продолжение таблицы 7", None, 0.97),
            (HEADERS, None, 0.96),
            (["Термостат, начало открытия", "80", "°C", "новый термостат"],
             ["Термостат, начало открытия", "8O", "°C", "новый термостат"], 0.94),
            (["Термостат, полное открытие", "95,0", "°C", "новый термостат"],
             ["Термостат, полное открытие", "95.0", "°C", "новый термостат"], 0.95),
            (["Насос, допустимый люфт вала", "0,05", "мм", "в радиальном направлении"], None, 0.71),
            ("", None, 1.0),
            ("Уровень охлаждающей жидкости проверяйте на холодном двигателе.", None, 0.97),
        ],
    },
]


def ocr_line(cells: list[str]) -> str:
    """Строка таблицы так, как её выдаёт OCR с сохранением колонок (разрыв от 3 пробелов)."""
    return "".join(cell.ljust(width + 3) if width else cell for cell, width in zip(cells, WIDTHS, strict=True)).rstrip()


def render_page(lines: list[tuple], printed: str, font_path: Path) -> bytes:
    width, height = 1240, 1754  # A4 при 150 dpi
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(str(font_path), 24)
    small = ImageFont.truetype(str(font_path), 18)
    draw.text((90, 50), "УЧЕБНЫЙ МАТЕРИАЛ. Скан, синтетические данные.", font=small, fill=90)
    y = 140
    columns = [90, 520, 700, 790]
    for truth, _, _ in lines:
        if isinstance(truth, list):
            for x, cell in zip(columns, truth, strict=True):
                draw.text((x, y), cell, font=font, fill=20)
            draw.line((90, y + 34, 1150, y + 34), fill=150)
        elif truth:
            draw.text((90, y), truth, font=font, fill=20)
        y += 48
    draw.text((width // 2, height - 80), printed, font=font, fill=20)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return buffer.getvalue()


def ocr_result() -> dict:
    pages = []
    for number, page in enumerate(PAGES, start=1):
        lines = []
        for truth, recognized, confidence in page["lines"]:
            value = recognized if recognized is not None else truth
            text = ocr_line(value) if isinstance(value, list) else value
            lines.append({"text": text, "confidence": confidence})
        lines.append({"text": "", "confidence": 1.0})
        lines.append({"text": page["printed"], "confidence": 0.99})
        pages.append({"pdf_page": number, "lines": lines})
    return {
        "fixture_scope": "Учебный результат OCR с намеренными ошибками. Синтетические данные.",
        "engine": "synthetic",
        "pages": pages,
    }


def build(out_dir: Path, font_path: Path) -> list[Path]:
    path = out_dir / FILENAME
    pdf = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    pdf.setTitle(TITLE)
    pdf.setAuthor("Учебный корпус Цифрового механика")
    for page in PAGES:
        png = render_page(page["lines"], page["printed"], font_path)
        pdf.drawImage(ImageReader(io.BytesIO(png)), 0, 0, width=A4[0], height=A4[1])
        pdf.showPage()
    pdf.save()
    ocr_path = out_dir / OCR_FILENAME
    ocr_path.write_text(json.dumps(ocr_result(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return [path, ocr_path]


def manifest_entry() -> dict:
    return {
        "document_id": DOCUMENT_ID,
        "revision": REVISION,
        "title": TITLE,
        "engine_models": [MODEL],
        "status": "approved",
        "file": FILENAME,
        "ocr": OCR_FILENAME,
        "note": "Скан без текстового слоя. Числа с подозрением на ошибку OCR не выдаются до сверки.",
        "pages": [{"pdf_page": number, "printed_page": page["printed"]} for number, page in enumerate(PAGES, start=1)],
    }
