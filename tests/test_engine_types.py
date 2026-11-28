"""Схема двигателя по модели: свой тип для каждой модели из руководств, общий вид для неизвестной."""

import json
import re
import struct
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / "app" / "web"
CFG = json.loads((WEB / "engine-types.json").read_text(encoding="utf-8"))


def engine_type(model: str) -> str:
    """Та же логика, что в app/web/car.js: первое подошедшее правило, иначе fallback."""
    for rule in CFG["models"]:
        if re.search(rule["pattern"], model, re.IGNORECASE):
            return rule["type"]
    return CFG["fallback"]


@pytest.mark.parametrize(
    ("model", "expected", "fuel"),
    [
        ("ЯМЗ-536", "inline6_diesel", "diesel"),
        ("ЯМЗ-534", "inline4_diesel", "diesel"),
        ("ЯМЗ-236М2", "v6_diesel", "diesel"),
        ("ЯМЗ-238", "v8_diesel", "diesel"),
        ("ЗМЗ-5234.10", "v8_petrol", "petrol"),
        ("ЗМЗ-40904.10", "inline4_petrol", "petrol"),
        ("ЗМЗ-40905.10", "inline4_petrol", "petrol"),
    ],
)
def test_each_manual_engine_gets_its_type(model, expected, fuel):
    assert engine_type(model) == expected
    assert CFG["types"][expected]["fuel"] == fuel


@pytest.mark.parametrize("model", ["УЧ-ДВС-А", "ТЕСТ-ДВС-1", "", "КАМАЗ-740"])
def test_unknown_engine_gets_generic_view(model):
    assert engine_type(model) == "generic" == CFG["fallback"]
    assert "не определён" in CFG["types"]["generic"]["label"]


def image_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if path.suffix == ".svg":
        box = re.search(rb'viewBox="0 0 (\d+) (\d+)"', data)
        return int(box.group(1)), int(box.group(2))
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    i = 2
    while i < len(data):
        marker, length = data[i + 1], struct.unpack(">H", data[i + 2 : i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack(">HH", data[i + 5 : i + 9])
            return w, h
        i += 2 + length
    raise AssertionError(f"не удалось прочитать размер {path}")


@pytest.mark.parametrize("key", sorted(CFG["types"]))
def test_type_image_exists_and_spots_inside(key):
    spec = CFG["types"][key]
    assert image_size(WEB / spec["image"]) == (spec["w"], spec["h"])
    for part, points in spec["spots"].items():
        assert part in CFG["parts"]
        for x, y in points:
            assert 0 <= x <= spec["w"] and 0 <= y <= spec["h"], (key, part, x, y)


def test_fuel_specific_parts_never_marked_on_other_fuel():
    for key, spec in CFG["types"].items():
        for part in spec["spots"]:
            fuel = CFG["parts"][part].get("fuel")
            assert fuel is None or spec["fuel"] in (None, fuel), (key, part)

