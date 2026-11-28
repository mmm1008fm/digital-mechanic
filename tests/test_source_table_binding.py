"""Сетка источника, а не релевантность, подтверждает колонку значения."""

from app.diagnostics.source_tables import bounded_rows, project


def test_selected_header_projects_only_its_value():
    grid = [[[("Показатель", 0, 1), ("УЧ-100", 1, 2), ("УЧ-200", 2, 3)],
             [("Порядок работы цилиндров", 0, 1), ("1-3-2-4", 1, 2), ("1-4-2-3", 2, 3)]]]
    statement, quote, _, _ = project(grid, "УЧ-100", "Порядок работы цилиндров 1-3-2-4 1-4-2-3")
    assert statement == "Порядок работы цилиндров 1-3-2-4"
    assert quote == "Показатель\nУЧ-100\nПорядок работы цилиндров\n1-3-2-4"


def test_partial_overlap_does_not_prove_column():
    grid = [[[("УЧ-100", 1, 3)], [("Порядок", 0, 1), ("1-3-2-4", 1, 2), ("1-4-2-3", 2, 3)]]]
    assert project(grid, "УЧ-100", "Порядок 1-3-2-4 1-4-2-3") is None


def test_repeated_header_is_ambiguous():
    grid = [[[("УЧ-100", 1, 2), ("УЧ-100", 2, 3)], [("Порядок", 0, 1), ("1-3-2-4", 1, 3)]]]
    assert project(grid, "УЧ-100", "Порядок 1-3-2-4") is None


def test_bounded_rows_restore_whole_cells_and_condition():
    grid = [[[("Зазор свечей", 0, 1), ("0,7 мм только на холодном двигателе.", 1, 2)],
             [("Напряжение", 0, 1), ("12 В", 1, 2)]]]
    assert bounded_rows(grid, "0,7 мм только на холодном двигателе. Напряжение 12 В") == [
        "Зазор свечей 0,7 мм только на холодном двигателе.", "Напряжение 12 В"]


def test_bounded_rows_do_not_merge_different_column_values():
    grid = [[[("Зазор", 0, 1), ("0,7 мм", 1, 2), ("0,8 мм", 2, 3)],
             [("Напряжение", 0, 1), ("12 В", 1, 3)]]]
    assert bounded_rows(grid, "Зазор 0,7 мм 0,8 мм Напряжение 12 В") is None


def test_projection_keeps_common_header_condition():
    grid = [[[("При температуре 80 °С", 0, 1), ("УЧ-100", 1, 2), ("УЧ-200", 2, 3)],
             [("Порядок", 0, 1), ("1-3-2-4", 1, 2), ("1-4-2-3", 2, 3)]]]
    result = project(grid, "УЧ-100", "Порядок 1-3-2-4 1-4-2-3")
    assert "При температуре 80 °С" in result[1]


def test_restored_table_row_keeps_separate_condition(monkeypatch):
    from types import SimpleNamespace as N
    from app.diagnostics import manual_blocks as m
    from app.knowledge.search import SearchHit
    text = "Зазор   0,7 мм   Измерять только на холодном двигателе.   Напряжение   12 В"
    hit = SearchHit(1, "s@1:p1:x", "УЧ-100", "s", "1", 1, None, "paragraph", None, None, text, 1)
    block = m.Block(hit, "Зазор 0,7 мм", text, m.clean(text), 1, True)
    row = {"evidence_id": hit.evidence_id, "kind": "paragraph", "text": text}
    table = [[[("Зазор", 0, 1), ("0,7 мм", 1, 2)],
              [("Условие", 0, 1), ("Измерять только на холодном двигателе.", 1, 2)],
              [("Напряжение", 0, 1), ("12 В", 1, 2)]]]
    # Синтетический текст начинается внутри строки условия, как перенос PDF.
    row["text"] = text.replace("Измерять", "Условие Измерять")
    block = m.replace(block, quote=m.clean(row["text"]))
    monkeypatch.setattr(m, "source_data", lambda *_: ([], "", [], table))
    restored = m.restore_table_rows(N(), [block], [(hit, None, [row])], lambda *_: False, "УЧ-100")
    assert any(b.statement == "Зазор 0,7 мм" for b in restored)
    assert all("Измерять только на холодном двигателе." in b.quote for b in restored)


def test_projection_preserves_original_numeric_rendering():
    grid = [[[("Показатель", 0, 1), ("УЧ-100", 1, 2), ("УЧ-200", 2, 3)],
             [("Момент затяжки", 0, 1), ("5 5 0 Нм", 1, 2), ("4 0 0 Нм", 2, 3)]]]
    result = project(grid, "УЧ-100", "Момент затяжки 550 Нм 400 Нм")
    assert result[0] == "Момент затяжки 550 Нм"


def test_common_value_does_not_need_projection():
    grid = [[[("Показатель", 0, 1), ("УЧ-100", 1, 2), ("УЧ-200", 2, 3)],
             [("Частота", 0, 1), ("5 5 0 мин-1", 1, 3)]]]
    assert project(grid, "УЧ-100", "Частота 550 мин-1") is None
