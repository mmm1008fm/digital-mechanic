"""Проверка экрана мастерской числами: контраст токенов по WCAG и размер целей нажатия.

    uv run --with playwright python tests/browser/workshop_check.py http://127.0.0.1:8000

Контраст считается по токенам из app/web/styles.css (светлая и тёмная тема). Текст должен
давать не меньше 7:1 (уровень AAA), подписи в цветных метках не меньше 4,5:1, рамки не меньше 3:1.
Цели нажатия на экране механика: не ниже 44 px (Apple HIG), главные действия не ниже 48 px, промежутки от 8 px. См. docs/design-principles.md.
"""

import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
CSS = (Path(__file__).resolve().parents[2] / "app" / "web" / "styles.css").read_text(encoding="utf-8")
errors: list[str] = []

TEXT = [("ink", "bg"), ("ink", "panel"), ("muted", "panel"), ("muted", "bg"), ("muted", "sidebar"), ("accent-text", "panel"), ("accent-text", "sidebar"), ("accent-ink", "accent"),
        ("ok-solid-ink", "ok-solid"), ("warn-solid-ink", "warn-solid"), ("bad-solid-ink", "bad-solid"), ("info-solid-ink", "info-solid")]
LABELS = [("ok", "ok-bg"), ("warn", "warn-bg"), ("bad", "bad-bg"), ("info", "info-bg")]
BORDERS = [("line", "panel"), ("line", "bg")]


def check(cond: bool, msg: str) -> None:
    print(("OK  " if cond else "FAIL") + " " + msg)
    if not cond:
        errors.append(msg)


def tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"--([a-z-]+):\s*(#[0-9a-fA-F]{6})", block))


def luminance(color: str) -> float:
    parts = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def ratio(first: str, second: str) -> float:
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


light = tokens(CSS[CSS.index(":root {") : CSS.index("@media (min-width: 900px)")])
dark_block = re.search(r"@media \(prefers-color-scheme: dark\) \{\s*:root \{(.*?)\}\s*\}", CSS, re.DOTALL).group(1)
themes = {"светлая": light, "тёмная": {**light, **tokens(dark_block)}}
for name, palette in themes.items():
    for pairs, floor, kind in ((TEXT, 7.0, "текст"), (LABELS, 4.5, "метка"), (BORDERS, 3.0, "рамка")):
        for front, back in pairs:
            value = ratio(palette[front], palette[back])
            check(value >= floor, f"{name} тема, {kind} {front} на {back}: {value:.1f}:1 (нужно {floor:g})")
check(not re.search(r"box-shadow|gradient\(", CSS), "в стилях нет теней и градиентов")
check(
    not re.search(r"system-ui|\bArial\b|Poppins|Manrope|Gilroy|\bRoboto\b|Golos|fonts\.googleapis|https?://", CSS, re.IGNORECASE),
    "шрифт не системный (Inter и Montserrat лежат файлами), внешних адресов в стилях нет",
)
check(not re.search(r"backdrop-filter|\bblur\(", CSS), "в стилях нет размытия и стекла")
faces = re.findall(r'@font-face \{ font-family: "([^"]+)"; font-weight: (\d+(?: \d+)?);[^}]*url\("(fonts/[^"]+\.woff2)"\)', CSS)
fonts_dir = Path(__file__).resolve().parents[2] / "app" / "web"
check(bool(faces) and all((fonts_dir / path).is_file() for _, _, path in faces), f"шрифты лежат в репозитории файлами woff2 ({len(faces)} начертаний)")
check(not re.search(r"font-weight: *(800|900)\b", CSS) and "--w-text: 400" in CSS, "в стилях нет начертаний жирнее 700, основной текст 400")
check(all((fonts_dir / "fonts" / name).is_file() for name in ("OFL-Inter.txt", "OFL-Montserrat.txt")), "тексты лицензий OFL лежат рядом со шрифтами")
literals = re.findall(r"#[0-9a-fA-F]{3,6}\b", CSS[CSS.index("* { box-sizing") :].split("@media print")[0])
check(not literals, f"цвета заданы только токенами (литералов вне токенов: {len(literals)})")

MEASURE = """() => [...document.querySelectorAll('button, select, textarea, a.button, .citation-meta .page-link, summary, .hint-chip')]
  .filter(node => node.offsetParent !== null)
  .map(node => { const box = node.getBoundingClientRect();
    return {text: (node.innerText || node.value || node.id || node.tagName).trim().slice(0, 40), h: Math.round(box.height), w: Math.round(box.width),
            primary: node.classList.contains('primary')}; })"""
# Частые вопросы в раскладке приложения машины (.car) — один сгруппированный список с разделителями,
# как в списках Apple HIG: строки стоят вплотную намеренно, правило зазора между кнопками к ним не относится.
GAPS = """() => { const boxes = [...document.querySelectorAll('.actions > *, .ask-buttons > *, body:not(.car) .hints > *')]
  .filter(node => node.offsetParent !== null).map(node => node.getBoundingClientRect());
  let least = 999;
  for (const a of boxes) for (const b of boxes) { if (a === b) continue;
    const sameRow = Math.abs(a.top - b.top) < 4, sameColumn = Math.abs(a.left - b.left) < 4;
    if (sameRow && b.left >= a.right) least = Math.min(least, b.left - a.right);
    if (sameColumn && b.top >= a.bottom) least = Math.min(least, b.top - a.bottom); }
  return Math.round(least); }"""

with sync_playwright() as p:
    browser = p.chromium.launch()
    for width, height, tag in [(1440, 900, "широкий"), (390, 844, "телефон")]:
        page = browser.new_page(viewport={"width": width, "height": height})
        page.goto(BASE + "/?view=all")
        page.wait_for_selector("#session:not([disabled])")
        page.select_option("#session", "demo-session-002")
        page.wait_for_selector(".status-anomaly")
        page.wait_for_selector("#hints .hint-chip")
        page.locator("#hints .hint-chip").first.click()
        page.wait_for_selector("#answers .answer")
        targets = page.evaluate(MEASURE)
        small = [item for item in targets if item["h"] < 44]
        check(not small, f"{tag}: все {len(targets)} целей нажатия не ниже 44 px" + (f", ниже: {small[:4]}" if small else ""))
        weak = [item for item in targets if item["primary"] and item["h"] < 48]
        check(not weak, f"{tag}: главные действия не ниже 48 px" + (f", ниже: {weak}" if weak else ""))
        gap = page.evaluate(GAPS)
        check(gap >= 8, f"{tag}: промежуток между соседними кнопками не меньше 8 px ({gap})")
        status = page.locator("#result-body > .status strong")
        size = page.evaluate("node => parseFloat(getComputedStyle(node).fontSize)", status.element_handle())
        check(size >= 22, f"{tag}: заголовок состояния {size:.0f} px")
        # Состояние называется словом в заголовке; цвет и значок не нужны (docs/design-principles.md).
        check(status.inner_text().strip() != "", f"{tag}: состояние названо словом")
        first_link = page.locator("#result-body .citation-meta .page-toggle").first
        check(first_link.is_visible() and "Страница" in first_link.inner_text(), f"{tag}: страница руководства видна у первого утверждения")
        check(page.evaluate("document.documentElement.scrollWidth") <= width, f"{tag}: нет горизонтальной прокрутки")
        page.close()
    browser.close()
print("ERRORS:", errors)
sys.exit(1 if errors else 0)
