from app.knowledge.extract import Fragment, _Table, parse_table, split_paragraph

# Вёрстка как у pypdf в режиме layout: колонки разделены тремя и более пробелами.
TWO_LINE_HEADER = [
    "Наименование соединения                Момент затяжки,      Примечание",
    "                                       Н·м (кгс·м)",
    "Болты крышек коренных подшипников      98–108 (10–11)       на холодном двигателе",
    "Болты крепления маховика               72–80 (7,3–8,2)",
    "Гайки крепления выпускного             20–25 (2,0–2,5)      затягивать",
    "коллектора                                                  равномерно",
]


def test_unit_line_joins_header_column():
    headers, _, rows = parse_table(TWO_LINE_HEADER)
    assert headers == ["Наименование соединения", "Момент затяжки, Н·м (кгс·м)", "Примечание"]
    assert rows[0] == ["Болты крышек коренных подшипников", "98–108 (10–11)", "на холодном двигателе"]


def test_empty_cell_keeps_column_alignment():
    _, _, rows = parse_table(TWO_LINE_HEADER)
    assert rows[1] == ["Болты крепления маховика", "72–80 (7,3–8,2)", ""]


def test_wrapped_text_joins_previous_row():
    _, _, rows = parse_table(TWO_LINE_HEADER)
    assert len(rows) == 3
    assert rows[2] == ["Гайки крепления выпускного коллектора", "20–25 (2,0–2,5)", "затягивать равномерно"]


def test_row_text_has_unit_from_second_header_line():
    headers, _, rows = parse_table(TWO_LINE_HEADER)
    fragment = Fragment("table_row", 230, "228", 1, " ".join(rows[0]), table_caption="Таблица 12. Моменты затяжки",
                        headers=headers, cells=rows[0])
    text = fragment.search_text()
    assert "Момент затяжки, Н·м (кгс·м): 98–108 (10–11)" in text
    flywheel = Fragment("table_row", 230, "228", 2, "", table_caption="Т", headers=headers, cells=rows[1])
    assert "Примечание" not in flywheel.search_text()


def test_continuation_without_repeated_header_uses_known_columns():
    headers, starts, _ = parse_table(TWO_LINE_HEADER)
    known = _Table("12", "Таблица 12. Моменты затяжки", headers, 229, starts)
    lines = ["Болты шатунов                          68–75 (6,9–7,6)      смазать резьбу"]
    names, _, rows = parse_table(lines, known)
    assert names == headers
    assert rows == [["Болты шатунов", "68–75 (6,9–7,6)", "смазать резьбу"]]


def test_list_items_become_separate_paragraphs():
    block = [
        "Перед проверкой зазоров:",
        "1. Снимите крышку головки цилиндров.",
        "2. Установите поршень первого цилиндра в ВМТ такта сжатия, совместив",
        "метки на шкиве и крышке распределительных шестерён.",
        "а) проверьте зазор щупом;",
    ]
    parts = split_paragraph(block)
    assert parts == [
        "Перед проверкой зазоров:",
        "1. Снимите крышку головки цилиндров.",
        "2. Установите поршень первого цилиндра в ВМТ такта сжатия, совместив метки на шкиве и крышке распределительных шестерён.",
        "а) проверьте зазор щупом;",
    ]


def test_long_page_text_is_split_by_sentences():
    sentence = "Давление масла в прогретом двигателе на холостом ходу должно быть не ниже 100 кПа. "
    block = [sentence.strip()] * 20
    parts = split_paragraph(block)
    assert len(parts) > 1
    assert all(len(part) <= 600 for part in parts)
    assert " ".join(parts) == " ".join(line.strip() for line in block)


def test_value_wider_than_centred_header_stays_in_its_column():
    lines = [
        "Узел                        Н·м          Примечание",
        "Болт головки            190–210          холодный",
    ]
    headers, _, rows = parse_table(lines)
    assert headers == ["Узел", "Н·м", "Примечание"]
    assert rows == [["Болт головки", "190–210", "холодный"]]


def test_continuation_first_row_without_digits_is_data():
    known = _Table("5", "Таблица 5. Указания", ["Узел", "Указание"], 3, [0, 18])
    lines = [
        "Пробка картера    затянуть до упора",
        "Болт крышки       45 Н·м",
    ]
    headers, _, rows = parse_table(lines, known)
    assert headers == ["Узел", "Указание"]
    assert rows == [["Пробка картера", "затянуть до упора"], ["Болт крышки", "45 Н·м"]]


def test_continuation_with_repeated_two_line_header_skips_it():
    headers, starts, _ = parse_table(TWO_LINE_HEADER)
    known = _Table("12", "Таблица 12. Моменты затяжки", headers, 230, starts)
    _, _, rows = parse_table([*TWO_LINE_HEADER[:2], "Болты крышки клапанов                  5–8 (0,5–0,8)"], known)
    assert rows == [["Болты крышки клапанов", "5–8 (0,5–0,8)", ""]]


def test_dash_wrap_keeps_value_with_its_subject():
    parts = split_paragraph(["Момент затяжки болтов крышки подшипника распределительного вала", "– 45 Н·м на холодном двигателе."])
    assert parts == ["Момент затяжки болтов крышки подшипника распределительного вала – 45 Н·м на холодном двигателе."]


def test_dash_items_after_colon_stay_separate():
    parts = split_paragraph(["Проверьте:", "– зазоры клапанов;", "– затяжку болтов."])
    assert parts == ["Проверьте:", "– зазоры клапанов;", "– затяжку болтов."]
