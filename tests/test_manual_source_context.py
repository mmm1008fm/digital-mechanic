"""Синтетическая геометрия, структура PDF и условия числовых норм."""
import hashlib
from types import SimpleNamespace as N

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NumberObject, DecodedStreamObject

from app.diagnostics import answerability as a, manual_blocks as m


def block(statement, quote=None):
    return N(statement=statement, quote=quote or statement)


def test_equivalent_scoped_norms_keep_operating_condition():
    selected = block("Зазоры клапанов: для впускных клапанов 0,2-0,3 мм; для выпускных клапанов 0,4-0,6 мм.")
    other = block("Зазоры клапанов: для впускных клапанов 0,20-0,30 мм; для выпускных клапанов 0,40-0,60 мм.")
    other.quote = "Регулировку зазоров клапанов проводить на холодном двигателе после остановки. " + other.statement
    assert a.contextual_norm("Какие зазоры клапанов?", selected, [other]) is other


@pytest.mark.parametrize("replacement", [
    "для впускных клапанов 0,4-0,6 мм; для выпускных клапанов 0,2-0,3 мм.",
    "для впускных клапанов 0,2-0,4 мм; для выпускных клапанов 0,4-0,6 мм.",
    "для впускных втулок 0,2-0,3 мм; для выпускных втулок 0,4-0,6 мм.",
])
def test_equal_numbers_do_not_prove_equal_scope(replacement):
    selected = block("Зазоры клапанов: для впускных клапанов 0,2-0,3 мм; для выпускных клапанов 0,4-0,6 мм.")
    other = block("Зазоры клапанов: " + replacement)
    other.quote = "Регулировку зазоров клапанов проводить на холодном двигателе. " + other.statement
    assert a.contextual_norm("Какие зазоры клапанов?", selected, [other]) is selected


def test_causal_sentence_is_not_operating_condition():
    selected = block("Зазоры клапанов: впускных клапанов 0,2-0,3 мм; выпускных клапанов 0,4-0,6 мм.")
    other = block(selected.statement, "Уменьшение зазоров клапанов может привести к перегреву. " + selected.statement)
    assert a.contextual_norm("Какие зазоры клапанов?", selected, [other]) is selected


def test_norm_equivalence_keeps_unit_and_boundary_operator():
    text = "Впускных клапанов 0,2-0,3 мм; выпускных клапанов 0,4-0,6 мм."
    assert a.norm_values(text) != a.norm_values(text.replace("мм", "см"))
    assert a.norm_values(text) != a.norm_values("Минимальные зазоры: " + text)


def test_unresolved_execution_qualifier_requires_refusal():
    selected = block("Прогиб ремня насоса составляет 6-9 мм.")
    other = block("В исполнении с составным шкивом насоса прогиб ремня составляет 6-9 мм.")
    assert a.contextual_norm("Какой прогиб ремня насоса?", selected, [other]) is None
    assert a.contextual_norm("Какой прогиб ремня насоса с составным шкивом?", selected, [other]) is other


def test_conditional_clause_is_not_an_execution_qualifier():
    selected = block("Зазор клапанов составляет 0,2 мм.")
    other = block("В том случае если после длительной работы появились шумы, зазор клапанов составляет 0,2 мм.")
    assert a.contextual_norm("Какой зазор клапанов?", selected, [other]) is selected


def test_figure_pointer_does_not_answer_order():
    text = "Затянуть гайки моментом 65-70 Нм в порядке, указанном на рис. 12."
    assert not a.sequence_supported("Какой момент и в каком порядке затянуть гайки?", text)
    assert a.sequence_supported("Какой момент затяжки гаек?", text)
    assert a.sequence_supported("Какой порядок?", "Последовательность: 1-4-2-3.")


def test_orphan_foreign_measurement_field_is_not_trimmed_into_an_answer():
    question = "Какое давление масла?"
    assert not a.complete_measure_context(question, "Давление масла 350-500 кПа. Заправочные объёмы, л: 20,5")
    assert a.complete_measure_context(question, "Давление масла 350-500 кПа при температуре, °C: 90")
    assert a.complete_measure_context(question, "Давление масла 350-500 кПа. Объём системы охлаждения, л: 15")
    assert a.complete_measure_context("Какой объём?", "Заправочные объёмы, л: 20,5")


def test_textbox_digits_removed_only_with_complete_text_alignment():
    rows = [("/P", "Пробки 25-30 Нм; герметик Фиксатор-6; для холодного узла.")]
    old = "Пробки 25-30 Нм; герметик Фиксатор-4 6; для холодного узла."
    assert m._repair_textboxes(old, rows, "4") == rows[0][1]
    assert m._repair_textboxes(old, rows, "3") == old
    assert m._repair_textboxes(old, [("/P", "Пробки 25-30 Нм; герметик Фиксатор-6.")], "4") == old


def test_heading_bounded_list_keeps_all_notes_and_restores_beginning():
    rows = [("/H2", "Предупреждения"), ("/LBody", "1. До проверки остановите узел. Если шум остался, заменить узел."),
            ("/LBody", "2. Работа запрещена. Допускается только при проверке."),
            ("/P", "Исключение действует только для стенда."),
            ("/H2", "Пуск"), ("/P", "После запуска")]
    quote = "Если шум остался, заменить узел. 2. Работа запрещена. Допускается только при проверке. Пуск После запуска"
    result = m._bounded_list_section(quote, "Работа запрещена.", rows, "")
    assert result == "Предупреждения 1. До проверки остановите узел. Если шум остался, заменить узел. 2. Работа запрещена. Допускается только при проверке. Исключение действует только для стенда."
    assert m._bounded_list_section(quote, "Работа запрещена.", rows[:-2], "") == quote
    assert m._bounded_list_section(quote, "Работа запрещена.", rows, "Оговорка к норме") == quote
    table = [("/TR" if role == "/H2" else role, text) for role, text in rows]
    assert m._bounded_list_section(quote, "Работа запрещена.", table, "") == quote


class Geometry:
    def __init__(self, chunks):
        self.chunks = chunks

    def extract_text(self, visitor_text):
        for value, x, y, size in self.chunks:
            visitor_text(value, [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, x, y], None, size)


def test_degree_is_supported_by_superscript_geometry():
    chunks = [("70-90", 10, 100, 10), ("0", 40, 103, 6), ("C", 45, 100, 10)]
    assert m._degree_markers(Geometry(chunks)) == [("70-900C", "70-90°C")]
    assert m._degree_markers(Geometry([chunks[0], ("0", 40, 100, 10), chunks[2]])) == []
    assert m._degree_markers(Geometry([chunks[0], chunks[1], ("mm", 45, 100, 10)])) == []


def synthetic_pdf(path):
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
    content = DecodedStreamObject()
    content.set_data(b'/P <</MCID 0>> BDC BT /F1 10 Tf 10 100 Td (Setting ) Tj ET EMC\n/Textbox <</MCID 1>> BDC BT /F1 10 Tf 48 100 Td (4 ) Tj ET EMC\n/P <</MCID 2>> BDC BT /F1 10 Tf 60 100 Td (25-30 Nm.) Tj ET EMC')
    page[NameObject("/Contents")] = writer._add_object(content)
    root = DictionaryObject({NameObject("/Type"): NameObject("/StructTreeRoot")})
    root_ref = writer._add_object(root)
    children = []
    for i, role in enumerate(["/P", "/Textbox", "/P"]):
        child = DictionaryObject({NameObject("/Type"): NameObject("/StructElem"), NameObject("/S"): NameObject(role), NameObject("/Pg"): writer.get_reference(page), NameObject("/P"): root_ref, NameObject("/K"): NumberObject(i)})
        children.append(writer._add_object(child))
    root[NameObject("/K")] = ArrayObject(children)
    writer._root_object[NameObject("/StructTreeRoot")] = root_ref
    writer.write(path)


def test_real_pdf_mcid_roles_and_registered_hash(tmp_path):
    path = tmp_path / "synthetic.pdf"
    synthetic_pdf(path)
    original = path.read_bytes()
    sha = hashlib.sha256(original).hexdigest()
    reader = PdfReader(path)
    rows, boxes = m._tagged_page(reader.pages[0], reader.trailer["/Root"]["/StructTreeRoot"])
    assert m._repair_textboxes("Setting 4 25-30 Nm.", rows, boxes) == "Setting 25-30 Nm."
    assert m._source_context(str(path), "0" * 64, (), 1) is None
    assert m._source_context(str(path), sha, (), 1)[0] == rows
    assert path.read_bytes() == original


def test_boundary_operators_remain_bound_to_their_own_quantity():
    first = "Зазоры: впускных клапанов не менее 0,2 мм; выпускных клапанов не более 0,4 мм."
    other = "Зазоры: выпускных клапанов не менее 0,4 мм; впускных клапанов не более 0,2 мм."
    assert a.norm_values(first) != a.norm_values(other)


def test_other_object_sequence_does_not_replace_requested_figure_order():
    text = "Болты затянуть в порядке, указанном на рис. 12. Порядок работы цилиндров 1-3-4-2."
    assert not a.sequence_supported("Какой порядок затяжки болтов?", text)
