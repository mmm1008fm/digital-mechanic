"""Привязка ячейки к шапке только по непротиворечивой структуре PDF."""

import re
from collections import defaultdict

from app.diagnostics.excerpts import clean


def compact(text):
    return re.sub(r"[\W_]", "", text).casefold()


def tagged_tables(page, root):
    """Вернуть сетки (текст, начало, конец), учитывая RowSpan и ColSpan."""
    content, stack = defaultdict(list), []

    def operand(op, args, *_):
        if op == b"BDC":
            stack.append(args[1].get("/MCID") if hasattr(args[1], "get") else None)
        elif op == b"BMC":
            stack.append(None)
        elif op == b"EMC" and stack:
            stack.pop()

    def text(value, *_):
        mcid = next((x for x in reversed(stack) if x is not None), None)
        if mcid is not None:
            content[int(mcid)].append(value)

    page.extract_text(visitor_operand_before=operand, visitor_text=text)
    page_id = page.indirect_reference.idnum

    def obj(value):
        return value.get_object() if hasattr(value, "get_object") else value

    def children(node):
        value = obj(node.get("/K", []))
        return value if isinstance(value, list) else [value]

    def value(node, pg=None):
        node = obj(node)
        if isinstance(node, int):
            return "".join(content.get(int(node), [])) if pg == page_id else ""
        if isinstance(node, list):
            return " ".join(value(x, pg) for x in node)
        if hasattr(node, "get"):
            pg = getattr(node.get("/Pg"), "idnum", pg)
            return value(node.get("/K", node.get("/MCID", [])), pg)
        return ""

    def descendants(node, role, pg=None):
        node = obj(node)
        if isinstance(node, list):
            for child in node:
                yield from descendants(child, role, pg)
        elif hasattr(node, "get"):
            pg = getattr(node.get("/Pg"), "idnum", pg)
            if node.get("/S") == role:
                yield node, pg
            else:
                yield from descendants(node.get("/K", []), role, pg)

    tables = []
    for table, pg in descendants(root.get("/K", []), "/Table"):
        occupied, rows, widths = {}, [], set()
        valid = True
        for ri, (row, row_page) in enumerate(descendants(table.get("/K", []), "/TR", pg)):
            cells, cursor = [], 0
            for cell in children(row):
                cell = obj(cell)
                if not hasattr(cell, "get") or cell.get("/S") not in ("/TD", "/TH"):
                    valid = False
                    break
                while occupied.get(cursor, 0) > ri:
                    cursor += 1
                attrs = obj(cell.get("/A", []))
                attrs = attrs if isinstance(attrs, list) else [attrs]
                attrs = [obj(a) for a in attrs]
                spans = [a for a in attrs if hasattr(a, "get") and a.get("/O") == "/Table"]
                col = int(spans[0].get("/ColSpan", 1)) if spans else 1
                rowspan = int(spans[0].get("/RowSpan", 1)) if spans else 1
                if not 1 <= col <= 128 or not 1 <= rowspan <= 128:
                    valid = False
                    break
                if any(occupied.get(c, 0) > ri for c in range(cursor, cursor + col)):
                    valid = False
                    break
                cells.append((clean(value(cell, row_page)), cursor, cursor + col))
                for c in range(cursor, cursor + col):
                    occupied[c] = ri + rowspan
                cursor += col
            width = max([cursor, *(c + 1 for c, until in occupied.items() if until > ri)])
            widths.add(width)
            rows.append(cells)
        if valid and len(widths) == 1 and any(cell[0] for row in rows for cell in row):
            tables.append(rows)
    return tables


def project(tables, model, statement):
    """Выбранная шапка должна целиком помещаться в одной ячейке нормы."""
    matches = []
    for table in tables:
        headers = [(ri, cell) for ri, row in enumerate(table) for cell in row
                   if compact(cell[0]) == compact(model)]
        if len(headers) != 1:
            continue
        hi, header = headers[0]
        for row in table[hi + 1:]:
            joined = clean(" ".join(c[0] for c in row))
            if compact(joined) != compact(statement):
                continue
            if len({compact(cell[0]) for cell in row[1:] if cell[0]}) <= 1:
                continue
            values = [cell for cell in row if cell[1] <= header[1] and cell[2] >= header[2]]
            if len(values) != 1 or not row or values[0] == row[0]:
                continue
            nonempty = [cell for cell in row if cell[0]]
            pattern = r"\s*".join("(" + r"\s*".join(re.escape(c) for c in cell[0] if not c.isspace()) + ")"
                                   for cell in nonempty)
            aligned = re.fullmatch(pattern, statement)
            if aligned is None:
                continue
            label = aligned.group(1)
            selected = aligned.group(nonempty.index(values[0]) + 1)
            context = [c[0] for c in table[hi] if c[1] == 0 and c != header and c[0]]
            matches.append((clean(label + " " + selected), "\n".join([*context, header[0], label, selected]),
                            joined, clean(" ".join(c[0] for c in table[hi]))))
    return matches[0] if len(matches) == 1 else None


def bounded_rows(tables, text):
    """Разделить склеенные строки по целым ячейкам исходной таблицы.

    Допускается одна колонка значений или одинаковые ячейки. Различающиеся
    значения требуют проекции шапки и здесь не превращаются в общую норму.
    """
    wanted = compact(text)
    matches = []
    if not wanted:
        return None
    for table in tables:
        texts = [clean(" ".join(c[0] for c in row)) for row in table]
        joined = "".join(compact(value) for value in texts)
        start = joined.find(wanted)
        if start < 0 or joined.find(wanted, start + 1) >= 0:
            continue
        offset, selected = 0, []
        valid = True
        for row, value in zip(table, texts, strict=True):
            end = offset + len(compact(value))
            if offset < start + len(wanted) and end > start:
                values = {compact(c[0]) for c in row[1:] if compact(c[0])}
                if len(values) > 1:
                    valid = False
                    break
                selected.append(value)
            offset = end
        if valid and len(selected) > 1:
            matches.append(selected)
    return matches[0] if len(matches) == 1 else None
