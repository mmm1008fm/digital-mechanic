"""Собирает учебные PDF-руководства для проверки поиска.

Все документы, модели, числа и страницы вымышлены. Каждая страница несёт
пометку «Учебный материал». Запуск из корня репозитория:

    uv run --group tools python -m app.knowledge.demo.build_demo_pdfs

Скрипт перезаписывает PDF рядом с собой. Содержание страниц задано ниже
данными, поэтому повторная сборка даёт тот же текст.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.knowledge.demo import build_demo_scan

HERE = Path(__file__).resolve().parent
FONT_DIRS = [Path("/usr/share/fonts/truetype/dejavu"), Path("/Library/Fonts"), Path("C:/Windows/Fonts")]
MARK = "УЧЕБНЫЙ МАТЕРИАЛ. Синтетические данные, не для ремонта."


@dataclass
class Table:
    caption: str
    headers: list[str]
    rows: list[list[str]]
    widths: list[int]


@dataclass
class Page:
    printed: str | None
    blocks: list[tuple[str, str] | Table] = field(default_factory=list)


@dataclass
class Manual:
    document_id: str
    revision: str
    title: str
    models: list[str]
    status: str
    note: str
    pages: list[Page]

    @property
    def filename(self) -> str:
        return f"{self.document_id}--{self.revision}.pdf"


CLEARANCE_HEADERS = ["Параметр", "Значение", "Ед.", "Условие"]
CLEARANCE_WIDTHS = [170, 80, 40, 210]
TORQUE_HEADERS = ["Этап", "Момент", "Ед.", "Условие"]
TORQUE_WIDTHS = [170, 80, 40, 210]


def manual_a(revision: str, intake: str, exhaust: str, final_torque: str, oil: str, status: str, note: str) -> Manual:
    model = "УЧ-ДВС-А"
    return Manual(
        document_id="demo-manual-a",
        revision=revision,
        title=f"Руководство по ремонту двигателя {model}",
        models=[model],
        status=status,
        note=note,
        pages=[
            Page(None, [
                ("title", f"Руководство по ремонту двигателя {model}"),
                ("p", f"Редакция {revision}. Учебный синтетический документ для проверки поиска."),
                ("p", f"Применимость: только двигатель {model}. Для двигателя УЧ-ДВС-Б используйте отдельное руководство."),
            ]),
            Page("II", [
                ("h", "Содержание"),
                ("p", "1. Общие сведения ........ 1"),
                ("p", "2. Диагностика посторонних шумов ........ 2"),
                ("p", "3. Нормативы и моменты затяжки ........ 3"),
                ("p", "4. Замена прокладки головки цилиндров ........ 5"),
            ]),
            Page("1", [
                ("h", "1. Общие сведения"),
                ("p", "Учебная процедура требует сопоставить машину и диагностическую сессию."),
                ("p", f"Перед работами сверьте табличку двигателя. Руководство применимо к модификации {model} с номером блока 4090.1002010."),
                ("p", "Корпус термостата 4090.1306010 и прокладка 4090.1003020 входят в комплект учебного ремонта."),
            ]),
            Page("2", [
                ("h", "2. Диагностика посторонних шумов"),
                ("p", "2.1. При сигнале DEMO_UNCLASSIFIED_SOUND прослушайте двигатель на холостом ходу и при частоте 1500 об/мин."),
                ("p", "2.2. Вероятные причины повторяющегося стука: увеличенные тепловые зазоры клапанов, ослабление затяжки болтов головки цилиндров, износ толкателей."),
                ("p", "2.3. Проверьте тепловые зазоры клапанов по таблице 3. Если зазоры в норме, проверьте момент затяжки болтов головки по таблице 4."),
                ("p", "2.4. Риск: эксплуатация с увеличенными зазорами ускоряет износ распределительного вала."),
                ("p", "2.5. Если давление масла ниже нормы, остановите двигатель и не продолжайте прослушивание."),
            ]),
            Page("3", [
                ("h", "3. Нормативы и моменты затяжки"),
                Table("Таблица 3. Тепловые зазоры клапанов", CLEARANCE_HEADERS, [
                    ["Впускной клапан", intake, "мм", "на холодном двигателе, 20 °C"],
                    ["Выпускной клапан", exhaust, "мм", "на холодном двигателе, 20 °C"],
                ], CLEARANCE_WIDTHS),
                ("p", "Зазор измеряйте щупом между коромыслом и стержнем клапана."),
                Table("Таблица 4. Момент затяжки болтов головки цилиндров", TORQUE_HEADERS, [
                    ["Предварительная затяжка", "40–60", "Н·м", "по схеме от центра к краям"],
                    ["Вторая затяжка", "90–110", "Н·м", "по той же схеме"],
                ], TORQUE_WIDTHS),
            ]),
            Page("4", [
                Table("Продолжение таблицы 4", TORQUE_HEADERS, [
                    ["Окончательная затяжка", final_torque, "Н·м", "на холодном двигателе"],
                    ["Контрольная подтяжка", final_torque, "Н·м", "после прогрева до 80 °C и остывания"],
                ], TORQUE_WIDTHS),
                ("h", "3.2. Давление масла"),
                ("p", f"Давление масла на холостом ходу должно быть не ниже {oil} при температуре масла 80 °C."),
            ]),
            Page("5", [
                ("h", "4. Замена прокладки головки цилиндров"),
                ("p", "4.1. Снимите головку цилиндров и очистите привалочные поверхности."),
                ("p", "4.2. Установите новую прокладку 4090.1003020 меткой вверх."),
                ("p", "4.3. Затяните болты головки цилиндров в три этапа по таблице 4, включая окончательную затяжку."),
                ("p", "4.4. После прогрева выполните контрольную подтяжку и проверьте тепловые зазоры клапанов по таблице 3."),
            ]),
        ],
    )


def manual_b() -> Manual:
    model = "УЧ-ДВС-Б"
    return Manual(
        document_id="demo-manual-b",
        revision="demo-1",
        title=f"Руководство по ремонту двигателя {model}",
        models=[model],
        status="approved",
        note="Соседняя модификация. Отрицательный пример для вопросов по УЧ-ДВС-А.",
        pages=[
            Page(None, [
                ("title", f"Руководство по ремонту двигателя {model}"),
                ("p", "Редакция demo-1. Учебный синтетический документ для проверки поиска."),
                ("p", f"Применимость: только двигатель {model}."),
            ]),
            Page("1", [
                ("h", "3. Нормативы и моменты затяжки"),
                Table("Таблица 3. Тепловые зазоры клапанов", CLEARANCE_HEADERS, [
                    ["Впускной клапан", "0,30–0,35", "мм", "на холодном двигателе, 20 °C"],
                    ["Выпускной клапан", "0,45–0,50", "мм", "на холодном двигателе, 20 °C"],
                ], CLEARANCE_WIDTHS),
                Table("Таблица 4. Момент затяжки болтов головки цилиндров", TORQUE_HEADERS, [
                    ["Окончательная затяжка", "170–180", "Н·м", "на холодном двигателе"],
                ], TORQUE_WIDTHS),
                ("p", "Давление масла на холостом ходу должно быть не ниже 80 кПа (0,8 кгс/см²) при температуре масла 80 °C."),
                ("p", "Блок цилиндров 4091.1002010 и прокладка 4091.1003020 применимы только к этой модификации."),
            ]),
        ],
    )


MANUALS = [
    manual_a(
        "demo-1", "0,25–0,30", "0,35–0,40", "190–210", "100 кПа (1,0 кгс/см²)",
        "approved", "Подтверждённая учебная редакция для УЧ-ДВС-А.",
    ),
    manual_a(
        "demo-2", "0,20–0,25", "0,30–0,35", "200–220", "120 кПа (1,2 кгс/см²)",
        "under_review", "Спорная редакция: значения отличаются от demo-1 и ещё не сверены мотористом.",
    ),
    manual_b(),
]


def register_font() -> str:
    for directory in FONT_DIRS:
        regular = directory / "DejaVuSans.ttf"
        bold = directory / "DejaVuSans-Bold.ttf"
        if regular.exists() and bold.exists():
            pdfmetrics.registerFont(TTFont("DemoSans", str(regular)))
            pdfmetrics.registerFont(TTFont("DemoSans-Bold", str(bold)))
            return "DemoSans"
    raise SystemExit("Нужен шрифт DejaVu Sans с кириллицей (пакет fonts-dejavu).")


def wrap(text: str, font: str, size: int, width: float) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if pdfmetrics.stringWidth(candidate, font, size) <= width:
            current = candidate
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def draw_table(pdf: canvas.Canvas, table: Table, font: str, x0: float, y: float) -> float:
    pdf.setFont(f"{font}-Bold", 10)
    pdf.drawString(x0, y, table.caption)
    y -= 16
    for index, row in enumerate([table.headers, *table.rows]):
        pdf.setFont(f"{font}-Bold" if index == 0 else font, 9)
        x = x0
        for cell, width in zip(row, table.widths, strict=True):
            pdf.drawString(x + 3, y, cell)
            x += width
        pdf.line(x0, y - 4, x0 + sum(table.widths), y - 4)
        y -= 16
    return y - 8


def build(manual: Manual, font: str, out_dir: Path) -> Path:
    path = out_dir / manual.filename
    pdf = canvas.Canvas(str(path), pagesize=A4, invariant=1)
    pdf.setTitle(f"{manual.title}. Редакция {manual.revision}")
    pdf.setAuthor("Учебный корпус Цифрового механика")
    width, height = A4
    left, right = 50, width - 50
    for page in manual.pages:
        pdf.setFont(font, 7)
        pdf.drawString(left, height - 30, MARK)
        pdf.drawRightString(right, height - 30, f"{manual.document_id} · {manual.revision}")
        y = height - 70
        for block in page.blocks:
            if isinstance(block, Table):
                y = draw_table(pdf, block, font, left, y)
                continue
            kind, text = block
            size = {"title": 16, "h": 12}.get(kind, 10)
            face = f"{font}-Bold" if kind in ("title", "h") else font
            for line in wrap(text, face, size, right - left):
                pdf.setFont(face, size)
                pdf.drawString(left, y, line)
                y -= size + 4
            y -= 6
        if page.printed is not None:
            pdf.setFont(font, 9)
            pdf.drawCentredString(width / 2, 30, page.printed)
        pdf.showPage()
    pdf.save()
    return path


def manifest() -> dict:
    return {
        "fixture_scope": "Учебный корпус. Документы, модели, числа и страницы вымышлены.",
        "documents": [
            {
                "document_id": manual.document_id,
                "revision": manual.revision,
                "title": manual.title,
                "engine_models": manual.models,
                "status": manual.status,
                "file": manual.filename,
                "note": manual.note,
                "pages": [
                    {"pdf_page": number, "printed_page": page.printed}
                    for number, page in enumerate(manual.pages, start=1)
                ],
            }
            for manual in MANUALS
        ]
        + [build_demo_scan.manifest_entry()],
    }


def main() -> None:
    font = register_font()
    for manual in MANUALS:
        print(build(manual, font, HERE).name)
    font_path = next(directory / "DejaVuSans.ttf" for directory in FONT_DIRS if (directory / "DejaVuSans.ttf").exists())
    for path in build_demo_scan.build(HERE, font_path):
        print(path.name)
    (HERE / "manifest.json").write_text(
        json.dumps(manifest(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("manifest.json")


if __name__ == "__main__":
    main()
