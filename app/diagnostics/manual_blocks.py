"""Ранжируемые утверждения и полные исходные блоки одной физической страницы."""

import json
import math
import re
from collections import Counter
from dataclasses import dataclass, replace
from functools import lru_cache

from app.diagnostics.excerpts import BOUNDARY, Excerpt, clean, has_unit, has_value, wrapped_row
from app.knowledge.search import SearchHit
from app.knowledge.text import terms

MAX_CANDIDATES = 16
MAX_BLOCK_CHARS = 8000
ITEM = re.compile(r"^\s*(?:[-–•\uf02d]|\d+[).])\s")


@dataclass(frozen=True)
class Block:
    hit: SearchHit
    statement: str
    passage: str
    quote: str
    ordinal: int
    retrieved: bool


def sentences(text: str) -> list[str]:
    # В отличие от excerpts.units предложение не режется по длине.
    pieces = BOUNDARY.split(text)
    result = []
    carry = ""
    for piece in pieces:
        piece = clean(carry + piece)
        if not piece:
            continue
        if len(piece) < 20 and len(re.findall(r"[^\W\d_]{2,}", piece)) < 2:
            carry = piece + " "
        else:
            result.append(piece)
            carry = ""
    if carry:
        result.append(carry.strip())
    return result


def balanced(text: str) -> bool:
    # Буквенный номер пункта не является закрывающей скобкой предложения.
    text = re.sub(r"(?m)^\s*[а-яё]\)\s+", "", text, flags=re.I)
    stack = []
    pairs = {")": "(", "]": "["}
    for char in text:
        if char in "([":
            stack.append(char)
        elif char in pairs and (not stack or stack.pop() != pairs[char]):
            return False
    return not stack


def without_model(question: str, model: str) -> str:
    names = re.findall(r"[^\W\d_]+|\d[\w.-]*", model.casefold())
    whole = re.sub(r"\W", "", model.casefold())

    def remove(match):
        token = match[0].casefold()
        compact = re.sub(r"\W", "", token)
        same = compact == whole or token in names
        # Сокращённое обозначение серии: буквенная марка и минимум три цифры.
        if re.search(r"\d{3}", compact) and not compact[:1].isdigit():
            same |= whole.startswith(compact)
        if token[:1].isdigit() and len(token) >= 3:
            same |= any(name[:1].isdigit() and (name.startswith(token) or token.startswith(name)) for name in names)
        return " " if same else match[0]

    stripped = clean(re.sub(r"\b[\w.-]+\b", remove, question))
    return re.sub(r"\b(\w+)\s+\1\b", r"\1", stripped, flags=re.I)


def list_condition(text: str) -> bool:
    """Вводное условие или инструкция с предложным обстоятельством."""
    from app.diagnostics.answerability import CONDITION, WORD, parse
    tags = {parse(word[0]).tag.POS for word in WORD.finditer(text)}
    return bool(CONDITION.search(text) or {"INFN", "PREP"} <= tags)


def collect(found_pages, foreign, model: str) -> list[Block]:
    retrieved = {hit.evidence_id for hit, _, _ in found_pages}
    seen_pages, seen = set(), set()
    blocks = []
    for hit, _, page in found_pages:
        key = (hit.document_id, hit.revision, hit.pdf_page)
        if key in seen_pages:
            continue
        seen_pages.add(key)
        # Упоминание модификации в первом предложении не задаёт область
        # всей страницы. Область наследуется только от исходной шапки.
        scope_rows = [clean(row["text"])[:200] for row in page[:2]
                      if row["kind"] == "heading" or clean(row["text"]) == clean(row["text"]).upper()]
        if page and re.search(r" {3,}", page[0]["text"]):
            from app.diagnostics.answerability import WORD, parse
            first_word = WORD.search(page[0]["text"])
            # Выравнивание бывает и внутри обычной инструкции «Для ...».
            # Шапка столбцов начинается именной группой.
            if first_word and parse(first_word[0]).tag.POS in ("NOUN", "ADJF"):
                scope_rows.append(clean(page[0]["text"])[:200])
        page_scope = re.sub(r"[–−]", "-", " ".join(scope_rows))
        if foreign(model, page_scope):
            continue
        for index, row in enumerate(page):
            if row["kind"] in ("heading", "toc") or not row["verified"]:
                continue
            body = clean(row["text"])
            context = []
            from app.diagnostics.answerability import WORD, parse, CONDITION
            nouns = {parse(w[0]).normal_form for w in WORD.finditer(body) if parse(w[0]).tag.POS == "NOUN"}
            for previous in page[max(0, index - 2):index]:
                preceding = clean(previous["text"])
                shared = nouns & {parse(w[0]).normal_form for w in WORD.finditer(preceding)
                                  if parse(w[0]).tag.POS == "NOUN"}
                if (previous["kind"] == "paragraph" and preceding.endswith((".", "!", "?", ";"))
                        and CONDITION.search(preceding) and shared and not foreign(model, preceding)):
                    if preceding[:1].islower():
                        preceding = " ".join(sentences(preceding)[1:])
                    if preceding:
                        context.append(preceding)
            # Многоколоночная строка требует исходной шапки с обозначениями.
            # Обозначение определяется по форме марки, а не перечню двигателей.
            brand = re.match(r"[^\W\d]+", model)
            if brand:
                model_header = re.compile(rf"\b{re.escape(brand[0])}\s*[-–−]\s*\d", re.I)
                for header in page[:index]:
                    value = clean(header["text"])
                    model_code = re.compile(rf"\b{re.escape(brand[0])}\s*[-–−]\s*\d[\w.-]*", re.I)
                    if (len(model_header.findall(value)) >= 2
                            and not re.search(r"\d", model_code.sub("", value))):
                        # Числовые характеристики оборудования рядом с перечнем
                        # исполнений не являются шапкой следующих строк.
                        context.append(value)
                    elif (not model_header.search(value)
                          and len(re.findall(rf"\b{re.escape(brand[0])}\s*[-–−]", value, re.I)) >= 2):
                        context.append(value)
                        following = next((item for item in page if item["ordinal"] == header["ordinal"] + 1), None)
                        if following and re.fullmatch(r"[\d\s./-]+", following["text"]):
                            context.append(clean(following["text"]))
            if row["kind"] == "table_row":
                table = [item for item in page if item["kind"] == "table_row"
                         and item["table_caption"] == row["table_caption"]]
                position = next(i for i, item in enumerate(table) if item["evidence_id"] == row["evidence_id"])
                body = clean(" ".join(item["text"] for item in wrapped_row(table, position, 0)))
                # Подписи лишь с этой страницы. Перенесённый заголовок не
                # становится дословной цитатой другой физической страницы.
                for label in [row["table_caption"], *json.loads(row["headers"])]:
                    if label and clean(label) not in body and any(clean(label) in clean(r["text"]) for r in page):
                        context.append(clean(label))
            # Пункты с общей вводной фразой сохраняются вместе. Самостоятельные
            # нумерованные абзацы не наследуют область соседнего пункта.
            begin = index
            while begin and ITEM.match(page[begin]["text"]):
                begin -= 1
            independent = (bool(re.match(r"^\d+[).]\s", body))
                           and not clean(page[begin]["text"]).endswith(":"))
            if independent:
                introduction = clean(page[begin]["text"])
                if (page[begin]["kind"] == "paragraph" and not ITEM.match(introduction)
                        and list_condition(introduction)):
                    context.append(introduction)
                begin = index
            end = index + 1
            if not independent and (body.endswith(":") or ITEM.match(body)):
                while end < len(page) and ITEM.match(page[end]["text"]):
                    end += 1
            # После числовой нормы следующий абзац нередко содержит условия
            # измерения. Сохраняем его, если повторён предмет текущего блока.
            while end < len(page) and not ITEM.match(page[end]["text"]):
                following = clean(page[end]["text"])
                common = {parse(w[0]).normal_form for w in WORD.finditer(body)
                          if parse(w[0]).tag.POS == "NOUN"} & {
                    parse(w[0]).normal_form for w in WORD.finditer(following) if parse(w[0]).tag.POS == "NOUN"}
                if CONDITION.search(following) and common and not foreign(model, following):
                    end += 1
                    body += " " + following
                else:
                    break
            source = clean(" ".join(item["text"] for item in page[begin:end])) if begin != index or end > index + 1 else body
            if row["kind"] != "table_row" and source[-1:] not in ".!?;:°º0123456789" and not re.search(r" {3,}", row["text"]):
                # Новый заголовок внутри PDF-абзаца не переносит свой оборванный
                # текст на законченный предыдущий раздел.
                headings = list(re.finditer(r"(?<!\w)(?:[А-ЯЁ]{2,}[- ]+){1,}[А-ЯЁ]{2,}(?=\s+[А-ЯЁ][а-яё])", source))
                if not headings or not source[:headings[-1].start()].rstrip().endswith((".", "!", "?")):
                    continue
                source = source[:headings[-1].start()].rstrip()
            # Не выдаём хвост перенесённого списка как законченную инструкцию.
            if re.search(r"[-–•]\s*$", source):
                whole = sentences(source)
                source = " ".join(whole[:-1])
            if source.endswith(":"):
                whole = sentences(source)
                source = " ".join(whole[:-1])
            if not source:
                continue
            # Продолжение предложения с предыдущей страницы не получает
            # выдуманного подлежащего. Завершённые последующие фразы доступны.
            if (begin == 0 and row["kind"] != "table_row" and source[:1].islower()
                    and not re.match(r"^[а-яё]\)\s", source, re.I)):
                complete = sentences(source)
                source = " ".join(complete[1:])
                if not source:
                    continue
            if any(foreign(model, entry) for entry in context):
                continue
            quote = "\n".join(dict.fromkeys([*(c for c in context if c not in source), source]))
            if len(quote) > MAX_BLOCK_CHARS or not balanced(quote) or quote.rstrip().endswith(":"):
                continue
            source_hit = replace(hit, evidence_id=row["evidence_id"], kind=row["kind"], section=row["section"],
                                 table_caption=row["table_caption"], excerpt=quote)
            atomic = sentences(source)
            # Вводная фраза и пункты одного списка образуют утверждение.
            # Предшествующие самостоятельные инструкции в его предмет не входят.
            inline = re.search(r":\s*[-–•\uf02d]", source)
            if inline is not None:
                introduction = sentences(source[:inline.start() + 1])[-1]
                start = source.rfind(introduction, 0, inline.start() + 1)
                atomic = [*sentences(source[:start]), source[start:]]
            for position, statement in enumerate(atomic):
                if len(terms(statement)) < 3 or foreign(model, statement):
                    continue
                signature = (key, statement, quote)
                if signature in seen:
                    continue
                seen.add(signature)
                passage = " ".join(atomic[max(0, position - 1):position + 3])
                blocks.append(Block(source_hit, statement, passage, quote, row["ordinal"], row["evidence_id"] in retrieved))
    return blocks


def restore_table_rows(store, blocks, found_pages, foreign, model):
    """Ранжировать целые исходные строки вместо склейки соседних полей."""
    originals = {row["evidence_id"]: row for _, _, page in found_pages for row in page}
    restored, seen = [], set()
    for block in blocks:
        row = originals.get(block.hit.evidence_id)
        source = clean(row["text"]) if row else ""
        parts = None
        if (row and row["kind"] == "paragraph" and re.search(r" {3,}", row["text"])
                and source and block.quote.endswith(source)):
            data = source_data(store, block)
            if data is not None:
                from app.diagnostics.source_tables import bounded_rows
                parts = bounded_rows(data[3], source)
        if parts is None:
            restored.append(block)
            continue
        prefix = block.quote[:-len(source)].strip()
        # Условие может занимать самостоятельную строку таблицы. Оно остаётся
        # в каждом восстановленном блоке, а не теряется между свойствами.
        from app.diagnostics.answerability import WORD, parse
        conditions = [part for part in parts if list_condition(part)
                      or ((first := WORD.search(part)) and parse(first[0]).tag.POS == "PREP")]
        for part in parts:
            quote = "\n".join(dict.fromkeys(x for x in (prefix, part, *conditions) if x))
            if foreign(model, quote):
                continue
            for statement in sentences(part):
                signature = (block.hit.evidence_id, statement, quote)
                if signature in seen:
                    continue
                seen.add(signature)
                restored.append(replace(block, statement=statement, passage=part, quote=quote,
                                        hit=replace(block.hit, excerpt=quote)))
    return restored


def shortlist(blocks: list[Block], question: str) -> list[Block]:
    known = [set(terms(block.statement)) for block in blocks]
    asked = set(terms(question))
    frequency = Counter(word for words in known for word in words)
    weights = [sum(math.log1p(len(blocks) / (1 + frequency[word])) for word in asked & words)
               / (1 + len(words) / 100) for words in known]
    ordered = sorted(range(len(blocks)), key=lambda i: -weights[i])
    selected, reserved = [], set()
    for i in sorted(ordered, key=lambda i: (not blocks[i].retrieved, blocks[i].hit.rank)):
        if blocks[i].retrieved and blocks[i].hit.evidence_id not in reserved:
            selected.append(i)
            reserved.add(blocks[i].hit.evidence_id)
    selected.extend(i for i in ordered if i not in selected)
    return [blocks[i] for i in selected[:MAX_CANDIDATES]]


def as_excerpt(block: Block) -> Excerpt:
    numeric = has_value(block.statement)
    return Excerpt(block.quote, 0, numeric and has_unit(block.statement), numeric, 0,
                   len(block.quote), core=block.statement)


def _letters(text: str) -> str:
    return "".join(re.findall(r"[^\W\d_]", text.casefold()))


def _tagged_page(page, root) -> tuple[list[tuple[str, str]], str]:
    """Текст MCID в порядке структуры; отдельные Textbox не входят в прозу."""
    from collections import defaultdict
    content, stack = defaultdict(list), []

    def operand(op, args, cm, tm):
        if op == b"BDC":
            stack.append(args[1].get("/MCID") if hasattr(args[1], "get") else None)
        elif op == b"BMC":
            stack.append(None)
        elif op == b"EMC" and stack:
            stack.pop()

    def text(value, cm, tm, font, size):
        mcid = next((value for value in reversed(stack) if value is not None), None)
        if mcid is not None:
            content[int(mcid)].append(value)

    page.extract_text(visitor_operand_before=operand, visitor_text=text)
    page_id = page.indirect_reference.idnum
    rows, boxes, seen = [], [], set()

    def walk(node, pg=None, roles=()):
        if hasattr(node, "idnum"):
            if node.idnum in seen:
                return
            seen.add(node.idnum)
        if hasattr(node, "get_object"):
            node = node.get_object()
        if isinstance(node, list):
            for child in node:
                walk(child, pg, roles)
        elif isinstance(node, int):
            if pg == page_id:
                value = "".join(content.get(int(node), []))
                if "/Textbox" in roles or "/Figure" in roles:
                    boxes.append(value)
                else:
                    rows.append((roles[-1] if roles else "", value))
        elif hasattr(node, "get"):
            own = node.get("/Pg")
            pg = getattr(own, "idnum", pg)
            role = str(node.get("/S", ""))
            walk(node.get("/K", node.get("/MCID", [])), pg, roles + ((role,) if role else ()))

    walk(root.get("/K", []))
    return rows, "".join(boxes)


def _repair_textboxes(quote: str, rows, boxes: str) -> str:
    """Заменять только доказанное вмешательство цифр из отдельных Textbox.

    Все буквы исходной цитаты должны совпасть с целой последовательностью
    структурных блоков. Условия и соседние абзацы при этом не отсекаются.
    """
    from difflib import SequenceMatcher
    wanted = _letters(quote)
    if not wanted or not re.search(r"\d", boxes):
        return quote
    letters = [_letters(value) for _, value in rows]
    whole = "".join(letters)
    start = whole.find(wanted)
    if start < 0 or whole.find(wanted, start + 1) >= 0:
        return quote
    offsets, offset = [], 0
    for value in letters:
        offsets.append((offset, offset + len(value)))
        offset += len(value)
    chosen = [i for i, (a, b) in enumerate(offsets) if a < start + len(wanted) and b > start]
    if not chosen:
        return quote
    first, last = chosen[0], chosen[-1]
    if offsets[first][0] != start or offsets[last][1] != start + len(wanted):
        return quote
    replacement = clean(" ".join(value for _, value in rows[first:last + 1]))
    if _letters(replacement) != wanted:
        return quote
    canonical = lambda s: "".join(re.findall(r"[^\W_]", s.casefold()))
    original, repaired = canonical(quote), canonical(replacement)
    removed = ""
    for op, a, b, c, d in SequenceMatcher(None, original, repaired, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        if op != "delete" or not original[a:b].isdigit():
            return quote
        removed += original[a:b]
    available = Counter(re.findall(r"\d", boxes))
    if not removed or Counter(removed) - available:
        return quote
    return replacement


def _bounded_list_section(quote: str, statement: str, rows, boxes: str) -> str:
    """Восстановить целый раздел списка между явными заголовками PDF.

    Граница таблицы не участвует. Текстовые выноски нельзя потерять, поэтому
    при их наличии секция остаётся исходной. Начало и конец раздела должны
    находиться на этой же странице; неподтверждённое продолжение не обрезается.
    """
    if _letters(boxes):
        return quote
    wanted = _letters(statement)
    positions = [i for i, (role, text) in enumerate(rows)
                 if role == "/LBody" and wanted and wanted in _letters(text)]
    if len(positions) != 1:
        return quote
    position = positions[0]
    headings = [i for i, (role, _) in enumerate(rows) if re.fullmatch(r"/H[1-6]", role)]
    previous = [i for i in headings if i < position]
    if not previous:
        return quote
    start = previous[-1]
    level = int(rows[start][0][-1])
    following = [i for i in headings if i > position and int(rows[i][0][-1]) <= level]
    if not following:
        return quote
    end = following[0]
    # Не переписывать цитату, когда новый раздел в неё не попал.
    crossing = _letters(rows[end][1]) in _letters(quote)
    if not crossing:
        return quote
    replacement = clean(" ".join(text for _, text in rows[start:end]))
    if (len(replacement) > MAX_BLOCK_CHARS or not balanced(replacement)
            or not replacement.endswith((".", "!", "?"))):
        return quote
    return replacement


def _degree_markers(page) -> list[tuple[str, str]]:
    """Верхний уменьшенный ноль перед С/С латиницей имеет роль градуса."""
    chunks = []

    def visit(value, cm, tm, font, size):
        if value.strip() and cm == [1, 0, 0, 1, 0, 0]:
            chunks.append((value.strip(), tm[4], tm[5], size))

    page.extract_text(visitor_text=visit)
    result = []
    for i in range(1, len(chunks) - 1):
        value, x, y, size = chunks[i]
        before, bx, by, bs = chunks[i - 1]
        after, ax, ay, az = chunks[i + 1]
        if (value != "0" or not before[-1:].isdigit() or not re.match(r"^[CС](?:\W|$)", after)
                or not .4 * bs <= size <= .8 * bs or not .15 * bs < y - by < .7 * bs
                or abs(ay - by) > .1 * bs or not bx < x < ax or ax - x > bs):
            continue
        j = i - 1
        digits = ""
        while j >= 0:
            part, px, py, ps = chunks[j]
            if abs(py - by) > .1 * bs or not re.fullmatch(r"[\d,–−+.-]+", part):
                break
            digits = part + digits
            j -= 1
        if digits:
            result.append((digits + "0" + after[0], digits + "°" + after[0]))
    return result


@lru_cache(maxsize=32)
def _source_context(path: str, expected: str, signature: tuple, number: int):
    import hashlib
    from io import BytesIO
    from pathlib import Path
    from pypdf import PdfReader
    data = Path(path).read_bytes()
    if number < 1 or hashlib.sha256(data).hexdigest() != expected:
        return None
    reader = PdfReader(BytesIO(data))
    page = reader.pages[number - 1]
    root = reader.trailer["/Root"].get("/StructTreeRoot")
    rows, boxes = _tagged_page(page, root.get_object()) if root else ([], "")
    from app.diagnostics.source_tables import tagged_tables
    tables = tagged_tables(page, root.get_object()) if root else []
    return rows, boxes, _degree_markers(page), tables


def source_context(store, block: Block) -> Block:
    """Узкое восстановление по проверенному оригиналу выбранной редакции.

    Поиск, оценка релевантности и область применимости не меняются.
    Ошибка чтения оставляет исходную цитату, без догадки по числам.
    """
    from pathlib import Path
    from pypdf.errors import PyPdfError
    try:
        record = store.document(block.hit.document_id, block.hit.revision)
        if record is None:
            return block
        stat = Path(record.path).stat()
        data = _source_context(record.path, record.sha256,
                               (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns),
                               block.hit.pdf_page)
        if data is None:
            return block
        rows, boxes, degrees, _ = data
        quote = _repair_textboxes(block.quote, rows, boxes)
        quote = _bounded_list_section(quote, block.statement, rows, boxes)
        for old, new in degrees:
            pattern = re.compile(r"(?<![\d.,])" + r"\s*".join(map(re.escape, old)) + r"(?!\w)")
            matches = list(pattern.finditer(quote))
            if len(matches) == 1:
                quote = pattern.sub(new, quote)
        if quote == block.quote:
            return block
        return replace(block, quote=quote, hit=replace(block.hit, excerpt=quote))
    except (OSError, ValueError, KeyError, IndexError, RuntimeError, TypeError, PyPdfError):
        return block


def source_table(store, block: Block, model: str) -> Block:
    """Структурная проекция не угадывает колонку по порядку чисел."""
    from pathlib import Path
    from pypdf.errors import PyPdfError
    from app.diagnostics.source_tables import project
    try:
        record = store.document(block.hit.document_id, block.hit.revision)
        if record is None:
            return block
        stat = Path(record.path).stat()
        data = _source_context(record.path, record.sha256,
                               (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns),
                               block.hit.pdf_page)
        projected = project(data[3], model, block.statement) if data else None
        if projected is None:
            return block
        statement, selected, row, header = projected
        from app.diagnostics.source_tables import compact
        lines = block.quote.splitlines()
        # Проекция заменяет только целую строку нормы и целую шапку.
        # Остальной исходный контекст, включая условия и примечания, остаётся.
        if sum(compact(line) == compact(row) for line in lines) != 1:
            return block
        kept = [line for line in lines if compact(line) not in {compact(row), compact(header)}]
        quote = "\n".join([*kept, selected])
        return replace(block, statement=statement, quote=quote, hit=replace(block.hit, excerpt=quote))
    except (OSError, ValueError, KeyError, IndexError, RuntimeError, TypeError, PyPdfError):
        return block


def source_data(store, block):
    """Чтение только зарегистрированной редакции, с проверкой её хеша."""
    from pathlib import Path
    from pypdf.errors import PyPdfError
    try:
        record = store.document(block.hit.document_id, block.hit.revision)
        if record is None:
            return None
        stat = Path(record.path).stat()
        return _source_context(record.path, record.sha256,
                               (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns),
                               block.hit.pdf_page)
    except (OSError, ValueError, KeyError, IndexError, RuntimeError, TypeError, PyPdfError):
        return None
