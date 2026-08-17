"""Domain-logic tests: stock movements, receiving, and menu-based deduction."""

import pandas as pd


class TestPathUnification:
    """The v2 bug: logic.py and config.py resolved to different folders."""

    def test_logic_writes_where_config_points(self, logic, cfg, tmp_path):
        logic.save_inventory(
            pd.DataFrame(
                [["동대문", "양파", "채소", "kg", 1, 0, "", "2026-08-01"]],
                columns=cfg.INVENTORY_COLUMNS,
            )
        )
        assert cfg.DATA_FILE.startswith(str(tmp_path))
        assert logic.load_inventory()["Item"].tolist() == ["양파"]


class TestLoadInventory:
    def test_missing_file_gives_typed_empty_frame(self, logic, cfg):
        df = logic.load_inventory()
        assert df.empty
        assert list(df.columns) == cfg.INVENTORY_COLUMNS

    def test_quantities_are_numeric_even_from_string_csv(self, logic, cfg):
        logic.save_inventory(
            pd.DataFrame(
                [["동대문", "양파", "채소", "kg", "12", "3", "", "2026-08-01"]],
                columns=cfg.INVENTORY_COLUMNS,
            )
        )
        df = logic.load_inventory()
        assert df["CurrentQty"].iloc[0] == 12.0
        assert (df["CurrentQty"] + 1).iloc[0] == 13.0


class TestUpsertInventoryItem:
    def test_creates_then_updates(self, logic):
        ok, _ = logic.upsert_inventory_item("동대문", "채소", "양파", "kg", 10, 2)
        assert ok
        ok, _ = logic.upsert_inventory_item("동대문", "채소", "양파", "kg", 25, 5)
        assert ok

        df = logic.load_inventory()
        assert len(df) == 1  # updated in place, not duplicated
        assert df["CurrentQty"].iloc[0] == 25.0

    def test_rejects_blank_item_name(self, logic):
        ok, msg = logic.upsert_inventory_item("동대문", "채소", "  ", "kg", 1, 0)
        assert not ok and "필수" in msg

    def test_rejects_negative_quantity(self, logic):
        ok, msg = logic.upsert_inventory_item("동대문", "채소", "양파", "kg", -5, 0)
        assert not ok and "0 이상" in msg

    def test_same_name_in_two_categories_stays_separate(self, logic):
        logic.upsert_inventory_item("동대문", "채소", "고추", "kg", 5, 0)
        logic.upsert_inventory_item("동대문", "향신료", "고추", "g", 300, 0)
        assert len(logic.load_inventory()) == 2


class TestRecordStockMovement:
    def test_in_increases_stock(self, logic):
        logic.upsert_inventory_item("동대문", "채소", "양파", "kg", 10, 2)
        ok, _ = logic.record_stock_movement("동대문", "채소", "양파", "kg", "IN", 5)
        assert ok
        assert logic.load_inventory()["CurrentQty"].iloc[0] == 15.0

    def test_out_decreases_stock(self, logic):
        logic.upsert_inventory_item("동대문", "채소", "양파", "kg", 10, 2)
        ok, _ = logic.record_stock_movement("동대문", "채소", "양파", "kg", "OUT", 4)
        assert ok
        assert logic.load_inventory()["CurrentQty"].iloc[0] == 6.0

    def test_out_beyond_stock_is_refused(self, logic):
        """v2 allowed stock to go negative, hiding data-entry mistakes."""
        logic.upsert_inventory_item("동대문", "채소", "양파", "kg", 3, 0)
        ok, msg = logic.record_stock_movement("동대문", "채소", "양파", "kg", "OUT", 10)
        assert not ok and "재고 부족" in msg
        assert logic.load_inventory()["CurrentQty"].iloc[0] == 3.0  # unchanged

    def test_refused_movement_writes_no_history(self, logic):
        logic.upsert_inventory_item("동대문", "채소", "양파", "kg", 3, 0)
        logic.record_stock_movement("동대문", "채소", "양파", "kg", "OUT", 10)
        assert logic.load_history().empty

    def test_out_on_unknown_item_is_refused(self, logic):
        ok, msg = logic.record_stock_movement("동대문", "채소", "없음", "kg", "OUT", 1)
        assert not ok and "등록되어 있지 않아" in msg

    def test_in_on_unknown_item_creates_it(self, logic):
        ok, _ = logic.record_stock_movement("동대문", "채소", "신규", "kg", "IN", 7)
        assert ok
        assert logic.load_inventory()["CurrentQty"].iloc[0] == 7.0

    def test_zero_and_negative_quantities_are_refused(self, logic):
        logic.upsert_inventory_item("동대문", "채소", "양파", "kg", 10, 0)
        assert not logic.record_stock_movement(
            "동대문", "채소", "양파", "kg", "IN", 0)[0]
        assert not logic.record_stock_movement(
            "동대문", "채소", "양파", "kg", "IN", -3)[0]

    def test_invalid_type_is_refused(self, logic):
        ok, msg = logic.record_stock_movement("동대문", "채소", "양파", "kg", "MOVE", 1)
        assert not ok and "IN 또는 OUT" in msg

    def test_history_survives_a_gappy_index(self, logic):
        """Regression: df.loc[len(df)] overwrote rows once the index had gaps."""
        logic.upsert_inventory_item("동대문", "채소", "양파", "kg", 100, 0)
        for _ in range(3):
            logic.record_stock_movement("동대문", "채소", "양파", "kg", "OUT", 1)

        hist = logic.load_history()
        hist = hist.drop(index=0).reset_index(drop=False)  # simulate a gap
        logic.save_history(hist.drop(columns=["index"]))

        logic.record_stock_movement("동대문", "채소", "양파", "kg", "OUT", 1)
        assert len(logic.load_history()) == 3


class TestConfirmReceipt:
    def _order(self, logic, cfg, order_id="o1"):
        logic.save_orders(
            pd.DataFrame(
                [[order_id, "2026-08-01", "동대문", "청과", "[]", "Pending",
                  "2026-08-01 10:00:00"]],
                columns=cfg.ORDERS_COLUMNS,
            )
        )

    def test_receiving_adds_stock_and_completes_order(self, logic, cfg):
        self._order(logic, cfg)
        ok, _ = logic.confirm_receipt(
            "o1", [{"cat": "채소", "item": "양파", "qty": 12, "unit": "kg"}]
        )
        assert ok
        assert logic.load_inventory()["CurrentQty"].iloc[0] == 12.0
        assert logic.load_orders()["Status"].iloc[0] == "Completed"
        assert logic.load_history()["Type"].iloc[0] == "IN"

    def test_double_receive_is_refused(self, logic, cfg):
        """A double-tap on the confirm button must not double the stock."""
        self._order(logic, cfg)
        items = [{"cat": "채소", "item": "양파", "qty": 12, "unit": "kg"}]
        logic.confirm_receipt("o1", items)
        ok, msg = logic.confirm_receipt("o1", items)
        assert not ok and "이미 입고" in msg
        assert logic.load_inventory()["CurrentQty"].iloc[0] == 12.0

    def test_unknown_order_is_refused(self, logic, cfg):
        ok, msg = logic.confirm_receipt("missing", [])
        assert not ok and "찾을 수 없습니다" in msg


class TestMenuCostBreakdown:
    def test_known_menu_returns_items_and_cost(self, logic):
        menus = logic.get_available_menus()
        assert menus, "recipe fixture data should be present"
        items, cost = logic.get_menu_cost_breakdown(menus[0], 1)
        assert items is not None
        assert cost >= 0

    def test_cost_scales_with_servings(self, logic):
        menu = logic.get_available_menus()[0]
        _, one = logic.get_menu_cost_breakdown(menu, 1)
        _, three = logic.get_menu_cost_breakdown(menu, 3)
        assert round(three, 0) == round(one * 3, 0)

    def test_unknown_menu_returns_error(self, logic):
        items, msg = logic.get_menu_cost_breakdown("없는메뉴", 1)
        assert items is None and "찾을 수 없습니다" in msg

    def test_zero_servings_is_refused(self, logic):
        items, msg = logic.get_menu_cost_breakdown("아무거나", 0)
        assert items is None and "1 이상" in msg


class TestDeductByMenu:
    """The headline correctness fix: grams converted into the stock's unit."""

    def test_grams_are_converted_into_kilograms(self, logic, seeded):
        # 치킨머커니 uses 100 g of 닭가슴살 (정육) per serving. Stock is in kg,
        # so 2 servings must remove 0.2 kg -- not 200.
        ok, _, _ = logic.deduct_by_menu("치킨머커니", 2, "동대문")
        assert ok

        inv = logic.load_inventory()
        chicken = inv[inv["Item"] == "닭가슴살 (정육)"]["CurrentQty"].iloc[0]
        assert chicken == 19.8

    def test_history_records_the_converted_amount(self, logic, seeded):
        logic.deduct_by_menu("치킨머커니", 2, "동대문")
        hist = logic.load_history()
        row = hist[hist["Item"] == "닭가슴살 (정육)"].iloc[0]
        assert row["Qty"] == 0.2
        assert row["Unit"] == "kg"
        assert row["Type"] == "OUT"

    def test_count_unit_items_are_reported_not_deducted(self, logic, cfg, seeded):
        """Subtracting grams from a box count would silently corrupt it."""
        import core.logic as L

        # Point a recipe ingredient at the box-tracked item.
        recipes = pd.DataFrame(
            [["테스트메뉴", "양파", 500.0]],
            columns=["menu", "ingredient", "qty_per_serving_g"],
        )
        recipes.to_csv(cfg.RECIPE_DB_FILE, index=False, encoding="utf-8-sig")

        ok, _, alerts = L.deduct_by_menu("테스트메뉴", 1, "동대문")
        assert ok
        assert logic.load_inventory().set_index("Item").loc["양파", "CurrentQty"] == 4.0
        assert any("양파" in a and "개수 단위" in a for a in alerts)

    def test_unknown_branch_is_refused(self, logic, seeded):
        ok, msg, _ = logic.deduct_by_menu("치킨머커니", 1, "없는지점")
        assert not ok and "알 수 없는 지점" in msg

    def test_items_not_stocked_at_branch_are_skipped(self, logic, seeded):
        ok, _, _ = logic.deduct_by_menu("치킨머커니", 1, "동대문")
        assert ok  # most recipe ingredients are not in the seeded stock

    def test_repeated_ref_id_does_not_deduct_twice(self, logic, seeded):
        """POS retry after a timeout must not double-deduct."""
        logic.deduct_by_menu("치킨머커니", 1, "동대문", ref_id="pos-order-77")
        after_first = logic.load_inventory().set_index("Item").loc[
            "닭가슴살 (정육)", "CurrentQty"]

        ok, msg, _ = logic.deduct_by_menu(
            "치킨머커니", 1, "동대문", ref_id="pos-order-77")
        assert ok and "이미 처리된" in msg

        after_retry = logic.load_inventory().set_index("Item").loc[
            "닭가슴살 (정육)", "CurrentQty"]
        assert after_first == after_retry

    def test_stock_is_clamped_at_zero_not_negative(self, logic, cfg, seeded):
        logic.upsert_inventory_item("동대문", "육류", "닭가슴살 (정육)", "kg", 0.05, 0)
        ok, _, alerts = logic.deduct_by_menu("치킨머커니", 1, "동대문")
        assert ok
        qty = logic.load_inventory().set_index("Item").loc[
            "닭가슴살 (정육)", "CurrentQty"]
        assert qty == 0.0
        assert any("재고 부족" in a for a in alerts)

    def test_sale_is_logged_with_margin(self, logic, seeded):
        logic.deduct_by_menu("치킨머커니", 1, "동대문", sale_price=15000)
        sales = logic.get_sales_summary()
        assert len(sales) == 1
        row = sales.iloc[0]
        assert row["SalePrice"] == 15000
        assert row["Margin"] == round(15000 - row["FoodCost"], 1)
        assert 0 < row["MarginRate"] <= 100


class TestLowStock:
    def test_reports_items_at_or_below_minimum(self, logic):
        logic.upsert_inventory_item("동대문", "채소", "양파", "kg", 1, 5)
        assert len(logic.get_low_stock_items("동대문")) == 1

    def test_ignores_items_with_no_minimum_set(self, logic):
        """MinQty of 0 means 'not tracked' -- reporting it buried real alerts."""
        logic.upsert_inventory_item("동대문", "채소", "양파", "kg", 0, 0)
        assert logic.get_low_stock_items("동대문") == []

    def test_filters_by_branch(self, logic):
        logic.upsert_inventory_item("동대문", "채소", "양파", "kg", 1, 5)
        logic.upsert_inventory_item("양재", "채소", "감자", "kg", 1, 5)
        assert len(logic.get_low_stock_items("양재")) == 1
        assert len(logic.get_low_stock_items()) == 2


class TestSalesSummary:
    def test_empty_log_returns_typed_frame(self, logic, cfg):
        df = logic.get_sales_summary()
        assert df.empty
        assert list(df.columns) == cfg.SALES_LOG_COLUMNS

    def test_date_range_filter(self, logic, cfg):
        pd.DataFrame(
            [["2026-08-01", "동대문", "A", 1, 100, 40, 60, 60.0, ""],
             ["2026-08-15", "동대문", "B", 1, 100, 40, 60, 60.0, ""]],
            columns=cfg.SALES_LOG_COLUMNS,
        ).to_csv(cfg.SALES_LOG_FILE, index=False, encoding="utf-8-sig")

        assert len(logic.get_sales_summary(start_date="2026-08-10")) == 1
        assert len(logic.get_sales_summary(end_date="2026-08-10")) == 1
        assert len(logic.get_sales_summary(branch="양재")) == 0


class TestVendorMapping:
    def test_item_match_beats_category_catch_all(self, logic, cfg):
        pd.DataFrame(
            [["채소", "양파", "양파전문", "010-1111-1111"],
             ["채소", "", "일반청과", "010-2222-2222"]],
            columns=cfg.VENDOR_COLUMNS,
        ).to_csv(cfg.VENDOR_FILE, index=False, encoding="utf-8-sig")

        mapping = logic.load_vendor_mapping()
        assert logic.get_vendor_for_item(mapping, "채소", "양파")["vendor"] == "양파전문"
        assert logic.get_vendor_for_item(mapping, "채소", "감자")["vendor"] == "일반청과"
        assert "Unknown" in logic.get_vendor_for_item(mapping, "육류", "닭")["vendor"]


class TestItemDb:
    def test_header_aliases_are_accepted(self, logic, cfg):
        pd.DataFrame(
            [["채소", "양파", "kg"]], columns=["카테고리", "품목", "단위"]
        ).to_csv(cfg.INV_DB, index=False, encoding="utf-8-sig")

        db = logic.load_item_db(cfg.INV_DB)
        assert db == [{"category": "채소", "item": "양파", "unit": "kg"}]

    def test_repeated_header_rows_are_dropped(self, logic, cfg):
        pd.DataFrame(
            [["Category", "Item", "Unit"], ["채소", "양파", "kg"]],
            columns=["Category", "Item", "Unit"],
        ).to_csv(cfg.INV_DB, index=False, encoding="utf-8-sig")
        assert len(logic.load_item_db(cfg.INV_DB)) == 1

    def test_duplicates_are_collapsed(self, logic, cfg):
        pd.DataFrame(
            [["채소", "양파", "kg"], ["채소", "양파", "kg"]],
            columns=["Category", "Item", "Unit"],
        ).to_csv(cfg.INV_DB, index=False, encoding="utf-8-sig")
        assert len(logic.load_item_db(cfg.INV_DB)) == 1
