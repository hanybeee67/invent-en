"""Storage-layer tests: atomicity, encodings, schema and type coercion."""

import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import storage


class TestAtomicWrite:
    def test_round_trip(self, tmp_path):
        path = str(tmp_path / "t.csv")
        df = pd.DataFrame({"a": [1, 2], "b": ["가", "나"]})
        storage.atomic_write_csv(df, path)
        assert storage.read_csv_safe(path)["b"].tolist() == ["가", "나"]

    def test_leaves_no_temp_files_behind(self, tmp_path):
        path = str(tmp_path / "t.csv")
        storage.atomic_write_csv(pd.DataFrame({"a": [1]}), path)
        leftovers = [f for f in os.listdir(tmp_path) if f.endswith(".tmp")]
        assert leftovers == []

    def test_previous_file_survives_a_failed_write(self, tmp_path):
        path = str(tmp_path / "t.csv")
        storage.atomic_write_csv(pd.DataFrame({"a": [1]}), path)

        class Exploding(pd.DataFrame):
            def to_csv(self, *a, **k):
                raise RuntimeError("disk full")

        with pytest.raises(RuntimeError):
            storage.atomic_write_csv(Exploding({"a": [9]}), path)

        # The old content must still be readable -- this is the whole point of
        # writing to a temp file and renaming.
        assert storage.read_csv_safe(path)["a"].tolist() == [1]
        assert [f for f in os.listdir(tmp_path) if f.endswith(".tmp")] == []

    def test_creates_missing_directories(self, tmp_path):
        path = str(tmp_path / "nested" / "deep" / "t.csv")
        storage.atomic_write_csv(pd.DataFrame({"a": [1]}), path)
        assert os.path.exists(path)


class TestReadCsvSafe:
    def test_missing_file_returns_empty(self, tmp_path):
        assert storage.read_csv_safe(str(tmp_path / "nope.csv")).empty

    def test_empty_file_returns_empty(self, tmp_path):
        path = tmp_path / "empty.csv"
        path.write_text("")
        assert storage.read_csv_safe(str(path)).empty

    def test_reads_cp949_korean(self, tmp_path):
        path = tmp_path / "legacy.csv"
        path.write_bytes("품목,수량\n양파,5\n".encode("cp949"))
        df = storage.read_csv_safe(str(path))
        assert df["품목"].tolist() == ["양파"]

    def test_reads_utf8_bom(self, tmp_path):
        path = tmp_path / "bom.csv"
        path.write_bytes("﻿Item,Qty\nOnion,5\n".encode("utf-8"))
        df = storage.read_csv_safe(str(path))
        assert "Item" in df.columns

    def test_commas_inside_quoted_korean_names_survive(self, tmp_path):
        # Delimiter sniffing used to mangle rows like this one.
        path = tmp_path / "q.csv"
        path.write_text(
            'Category,Item,Unit\n채소,"양파, 대파",kg\n', encoding="utf-8-sig"
        )
        df = storage.read_csv_safe(str(path))
        assert df["Item"].tolist() == ["양파, 대파"]
        assert list(df.columns) == ["Category", "Item", "Unit"]


class TestEnsureSchema:
    def test_adds_missing_columns(self):
        out = storage.ensure_schema(pd.DataFrame({"a": [1]}), ["a", "b"])
        assert list(out.columns) == ["a", "b"]

    def test_drops_extra_columns_and_orders(self):
        out = storage.ensure_schema(pd.DataFrame({"b": [1], "z": [2], "a": [3]}),
                                    ["a", "b"])
        assert list(out.columns) == ["a", "b"]

    def test_empty_frame_gets_columns(self):
        out = storage.ensure_schema(pd.DataFrame(), ["a", "b"])
        assert list(out.columns) == ["a", "b"]
        assert out.empty

    def test_strips_bom_from_headers(self):
        out = storage.ensure_schema(pd.DataFrame({"﻿Category": [1]}),
                                    ["Category"])
        assert out["Category"].tolist() == [1]


class TestCoerceNumeric:
    def test_strings_become_numbers(self):
        out = storage.coerce_numeric(pd.DataFrame({"q": ["5", "7"]}), ["q"])
        assert out["q"].sum() == 12

    def test_blanks_and_junk_become_zero(self):
        out = storage.coerce_numeric(pd.DataFrame({"q": ["", None, "abc"]}), ["q"])
        assert out["q"].tolist() == [0.0, 0.0, 0.0]

    def test_missing_column_is_created(self):
        out = storage.coerce_numeric(pd.DataFrame({"a": [1]}), ["q"])
        assert out["q"].tolist() == [0.0]

    def test_arithmetic_works_after_coercion(self):
        # Before coercion this raised TypeError / concatenated strings.
        out = storage.coerce_numeric(pd.DataFrame({"q": ["10"]}), ["q"])
        assert (out["q"] + 5).iloc[0] == 15.0


class TestCleanText:
    def test_maps_null_like_values_to_empty(self):
        for value in (None, "nan", "None", "NaT", "  "):
            assert storage.clean_text(value) == ""

    def test_trims(self):
        assert storage.clean_text("  양파 ") == "양파"


class TestLockedTable:
    def test_writes_on_clean_exit(self, tmp_path):
        path = str(tmp_path / "t.csv")
        with storage.locked_table(path, ["a", "b"]) as box:
            box[0] = pd.DataFrame([[1, 2]], columns=["a", "b"])
        assert storage.read_csv_safe(path)["a"].tolist() == [1]

    def test_leaves_file_untouched_when_body_raises(self, tmp_path):
        path = str(tmp_path / "t.csv")
        storage.atomic_write_csv(pd.DataFrame([[1, 2]], columns=["a", "b"]), path)

        with pytest.raises(ValueError):
            with storage.locked_table(path, ["a", "b"]) as box:
                box[0] = pd.DataFrame([[9, 9]], columns=["a", "b"])
                raise ValueError("business rule violated")

        assert storage.read_csv_safe(path)["a"].tolist() == [1]

    def test_lock_is_released_after_use(self, tmp_path):
        path = str(tmp_path / "t.csv")
        with storage.locked_table(path, ["a"]) as box:
            box[0] = pd.DataFrame({"a": [1]})
        # A second acquisition must not block.
        with storage.locked_table(path, ["a"]) as box:
            box[0] = pd.DataFrame({"a": [2]})
        assert storage.read_csv_safe(path)["a"].tolist() == [2]


class TestSnapshot:
    def test_creates_a_copy(self, tmp_path):
        src = str(tmp_path / "t.csv")
        storage.atomic_write_csv(pd.DataFrame({"a": [1]}), src)
        dest = storage.snapshot_file(src, str(tmp_path / "snaps"))
        assert dest and os.path.exists(dest)

    def test_missing_source_returns_none(self, tmp_path):
        assert storage.snapshot_file(str(tmp_path / "no.csv"),
                                    str(tmp_path / "snaps")) is None
