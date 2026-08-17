"""Unit-conversion tests.

These cover the bug that silently destroyed stock accuracy: a recipe line
expressed in grams being subtracted directly from stock counted in kg, boxes
or pieces.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import units


class TestNormalizeUnit:
    def test_trims_and_lowercases(self):
        assert units.normalize_unit("  KG  ") == "kg"

    def test_strips_parenthetical_notes(self):
        # Real item databases contain entries like "kg (20kg 1박스)".
        assert units.normalize_unit("kg (20kg 1박스)") == "kg"

    def test_null_like_values_become_empty(self):
        for value in (None, "", "nan", "-", "None"):
            assert units.normalize_unit(value) == ""


class TestMassConversion:
    def test_grams_to_kilograms(self):
        assert units.convert_grams(1500, "kg") == 1.5

    def test_grams_to_grams_is_identity(self):
        assert units.convert_grams(250, "g") == 250.0

    def test_grams_to_milligrams(self):
        assert units.convert_grams(2, "mg") == 2000.0

    def test_korean_market_unit(self):
        # 1 근 = 600 g
        assert units.convert_grams(1200, "근") == 2.0

    def test_korean_alias_for_kilogram(self):
        assert units.convert_grams(2000, "킬로그램") == 2.0


class TestVolumeConversion:
    def test_grams_to_litres(self):
        assert units.convert_grams(2000, "L") == 2.0

    def test_grams_to_millilitres(self):
        assert units.convert_grams(30, "ml") == 30.0


class TestUnconvertibleUnits:
    def test_count_units_return_none(self):
        # Guessing a gram weight for a box would corrupt the count, so the
        # conversion must decline rather than approximate.
        for unit in ("box", "ea", "pcs", "박스", "개", "봉지", "통"):
            assert units.convert_grams(100, unit) is None, unit

    def test_blank_unit_returns_none(self):
        assert units.convert_grams(100, "") is None
        assert units.convert_grams(100, None) is None

    def test_unknown_unit_returns_none(self):
        assert units.convert_grams(100, "무언가") is None

    def test_problem_description_names_the_unit(self):
        message = units.describe_unit_problem("box")
        assert "box" in message
        assert "개수 단위" in message

    def test_blank_unit_description_asks_for_registration(self):
        assert "단위가 비어" in units.describe_unit_problem("")


class TestClassifiers:
    def test_mass_classifier(self):
        assert units.is_mass_unit("kg")
        assert not units.is_mass_unit("box")

    def test_volume_classifier(self):
        assert units.is_volume_unit("L")
        assert not units.is_volume_unit("kg")

    def test_count_classifier(self):
        assert units.is_count_unit("박스")
        assert not units.is_count_unit("g")

    def test_supported_units_are_all_convertible(self):
        for unit in units.supported_units():
            assert units.convert_grams(1000, unit) is not None
