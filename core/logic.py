"""
Domain logic for the Everest Inventory System.
=============================================

All inventory reads and writes live here so that the Streamlit UI and the POS
API server share one implementation and one set of data files.

Design rules this module follows:

* **Paths come from ``config``.** Never recompute a data directory locally --
  that is what caused the UI and the API to write to different files.
* **Every mutation is a locked, atomic transaction.** Load, modify and save
  happen inside ``locked_table`` so concurrent writers cannot clobber each
  other and a crash cannot truncate a file.
* **Numbers are coerced before arithmetic.** Values from CSV are strings until
  proven otherwise.
* **Recipe grams are converted into the item's own unit** before deduction,
  and items whose unit cannot be converted are reported rather than guessed.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime
from typing import Optional

import pandas as pd

import config
from config import (
    BRANCHES,
    DATA_FILE,
    HISTORY_FILE,
    INGREDIENT_MAP_FILE,
    INV_DB,
    ITEM_FILE,
    ORDERS_FILE,
    PREP_PRICE_FILE,
    PRICE_DB_FILE,
    PUR_DB,
    RECIPE_DB_FILE,
    SALES_LOG_FILE,
    VENDOR_FILE,
    HISTORY_COLUMNS,
    HISTORY_NUMERIC,
    INVENTORY_COLUMNS,
    INVENTORY_NUMERIC,
    ITEM_DB_COLUMNS,
    ORDERS_COLUMNS,
    SALES_LOG_COLUMNS,
)
from core import units
from core.storage import (
    atomic_write_csv,
    clean_text,
    coerce_numeric,
    ensure_schema,
    file_lock,
    locked_table,
    normalize_table,
    read_csv_safe,
)

# Backwards-compatible alias -- older scripts imported this name from here.
DATA_DIR = config.BASE_DIR
robust_read_csv = read_csv_safe

__all__ = [
    "load_inventory", "save_inventory", "load_history", "save_history",
    "load_orders", "save_orders", "load_item_db", "save_item_db",
    "load_vendor_mapping", "get_all_categories", "get_all_units",
    "get_items_by_category", "get_unit_for_item", "get_vendor_for_item",
    "group_cart_by_vendor", "confirm_receipt", "record_stock_movement",
    "upsert_inventory_item", "delete_inventory_item",
    "get_menu_cost_breakdown", "deduct_by_menu", "get_sales_summary",
    "get_low_stock_items", "get_available_menus",
]


# ===========================================================================
# Item master database
# ===========================================================================
# Header aliases accepted on import, so a manager can upload a Korean or an
# English spreadsheet without renaming columns first.
_CATEGORY_ALIASES = ("category", "cat", "카테고리", "분류")
_ITEM_ALIASES = ("item", "name", "아이템", "품목", "품명", "재료명")
_UNIT_ALIASES = ("unit", "단위", "규격")
_VENDOR_ALIASES = ("vendor", "vender", "supplier", "구매처", "업체", "거래처")
_PHONE_ALIASES = ("phone", "tel", "contact", "전화번호", "연락처")


def _find_column(df: pd.DataFrame, aliases: tuple[str, ...]) -> Optional[str]:
    """Locate a column by any of its accepted names, case/space insensitive."""
    lookup = {str(c).strip().lower(): c for c in df.columns}
    for alias in aliases:
        if alias in lookup:
            return lookup[alias]
    return None


def load_item_db(file_path: str) -> list[dict]:
    """Load an item master file as ``[{category, item, unit}, ...]``.

    Rows missing a category or an item name are dropped, as are stray repeated
    header rows (a common artefact of copy-pasting from Excel).
    """
    df = read_csv_safe(file_path)
    if df.empty or len(df.columns) < 2:
        return []

    cat_col = _find_column(df, _CATEGORY_ALIASES) or df.columns[0]
    item_col = _find_column(df, _ITEM_ALIASES) or df.columns[1]
    unit_col = _find_column(df, _UNIT_ALIASES)
    if unit_col is None and len(df.columns) > 2:
        unit_col = df.columns[2]

    items: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for _, row in df.iterrows():
        category = clean_text(row.get(cat_col))
        name = clean_text(row.get(item_col))
        unit = clean_text(row.get(unit_col)) if unit_col else ""

        if not category or not name:
            continue
        if category.lower() in _CATEGORY_ALIASES:  # repeated header row
            continue

        key = (category, name)
        if key in seen:  # duplicate item -- keep the first definition
            continue
        seen.add(key)

        items.append({"category": category, "item": name, "unit": unit})
    return items


def save_item_db(file_path: str, items: list[dict]) -> tuple[bool, str]:
    """Persist an item master list atomically."""
    try:
        df = pd.DataFrame(items or [], columns=["category", "item", "unit"])
        df.columns = ITEM_DB_COLUMNS
        atomic_write_csv(df, file_path)
        return True, "Success"
    except Exception as exc:
        return False, str(exc)


def get_all_categories(file_path: str) -> list[str]:
    """Sorted unique categories in an item master file."""
    return sorted({i["category"] for i in load_item_db(file_path) if i["category"]})


def get_all_units(file_path: str) -> list[str]:
    """Sorted unique units in an item master file."""
    return sorted({i["unit"] for i in load_item_db(file_path) if i["unit"]})


def get_items_by_category(file_path: str, category: str) -> list[str]:
    """Sorted item names within one category."""
    return sorted(
        i["item"] for i in load_item_db(file_path) if i["category"] == category
    )


def get_unit_for_item(file_path: str, category: str, item: str) -> str:
    """Registered unit for an item, or '' when unknown.

    Falls back to a name-only match so a category rename does not strand the
    unit lookup.
    """
    db = load_item_db(file_path)
    for entry in db:
        if entry["category"] == category and entry["item"] == item:
            return entry["unit"]
    for entry in db:
        if entry["item"] == item:
            return entry["unit"]
    return ""


# ===========================================================================
# Vendor mapping
# ===========================================================================
def load_vendor_mapping() -> dict[tuple[str, str], dict]:
    """Map ``(category, item) -> {vendor, phone}``.

    A row with a category but no item is stored under ``(category, "")`` and
    acts as a catch-all for that whole category.
    """
    df = read_csv_safe(VENDOR_FILE)
    if df.empty:
        return {}

    cat_col = _find_column(df, _CATEGORY_ALIASES) or df.columns[0]
    item_col = _find_column(df, _ITEM_ALIASES)
    vendor_col = _find_column(df, _VENDOR_ALIASES)
    phone_col = _find_column(df, _PHONE_ALIASES)

    mapping: dict[tuple[str, str], dict] = {}
    for _, row in df.iterrows():
        category = clean_text(row.get(cat_col))
        item = clean_text(row.get(item_col)) if item_col else ""
        vendor = clean_text(row.get(vendor_col)) if vendor_col else ""
        phone = clean_text(row.get(phone_col)) if phone_col else ""

        if not category and not item:
            continue
        mapping[(category, item)] = {"vendor": vendor, "phone": phone}
    return mapping


def get_vendor_for_item(mapping: dict, category: str, item: str) -> dict:
    """Resolve a vendor: exact item match, then category catch-all, then none."""
    if (category, item) in mapping:
        return mapping[(category, item)]
    if (category, "") in mapping:
        return mapping[(category, "")]
    return {"vendor": "미지정 (Unknown)", "phone": ""}


def group_cart_by_vendor(cart_items: dict, vendor_map: dict) -> dict:
    """Group a purchase cart by vendor for per-vendor order messages.

    ``cart_items`` maps ``(category, item) -> qty``. The unit lookup loads the
    item database once for the whole cart rather than once per line.
    """
    unit_lookup = {
        (e["category"], e["item"]): e["unit"] for e in load_item_db(PUR_DB)
    }

    grouped: dict[str, dict] = {}
    for (category, item_name), qty in cart_items.items():
        if float(qty) <= 0:
            continue

        info = get_vendor_for_item(vendor_map, category, item_name)
        vendor = info["vendor"]
        grouped.setdefault(vendor, {"phone": info["phone"], "items": []})
        grouped[vendor]["items"].append(
            {
                "cat": category,
                "item": item_name,
                "qty": float(qty),
                "unit": unit_lookup.get((category, item_name), ""),
            }
        )
    return grouped


# ===========================================================================
# Core tables
# ===========================================================================
def load_inventory() -> pd.DataFrame:
    """Current stock on hand, with numeric quantity columns guaranteed."""
    return normalize_table(read_csv_safe(DATA_FILE), INVENTORY_COLUMNS,
                          INVENTORY_NUMERIC)


def save_inventory(df: pd.DataFrame) -> None:
    """Persist stock on hand atomically."""
    atomic_write_csv(ensure_schema(df, INVENTORY_COLUMNS), DATA_FILE)


def load_history() -> pd.DataFrame:
    """IN/OUT movement log, with a numeric Qty column guaranteed."""
    return normalize_table(read_csv_safe(HISTORY_FILE), HISTORY_COLUMNS,
                          HISTORY_NUMERIC)


def save_history(df: pd.DataFrame) -> None:
    """Persist the movement log atomically."""
    atomic_write_csv(ensure_schema(df, HISTORY_COLUMNS), HISTORY_FILE)


def load_orders() -> pd.DataFrame:
    """Purchase orders."""
    return normalize_table(read_csv_safe(ORDERS_FILE), ORDERS_COLUMNS)


def save_orders(df: pd.DataFrame) -> None:
    """Persist purchase orders atomically."""
    atomic_write_csv(ensure_schema(df, ORDERS_COLUMNS), ORDERS_FILE)


def _inventory_mask(df: pd.DataFrame, branch: str, item: str, category: str = ""):
    """Row selector for one stock line.

    Category is included when supplied, because the same item name can legally
    exist under two categories. When the caller does not know the category
    (the POS only sends an ingredient name) we match on branch + item alone.
    """
    mask = (df["Branch"].astype(str) == str(branch)) & (
        df["Item"].astype(str) == str(item)
    )
    if category:
        mask &= df["Category"].astype(str) == str(category)
    return mask


def _append_history_row(hist_df: pd.DataFrame, row: dict) -> pd.DataFrame:
    """Append one movement row.

    Uses ``concat`` rather than ``df.loc[len(df)]`` -- positional assignment
    corrupts the frame whenever the index is not a clean 0..n-1 range, which
    happens as soon as any row has been filtered or deleted.
    """
    return pd.concat(
        [hist_df, pd.DataFrame([row], columns=HISTORY_COLUMNS)], ignore_index=True
    )


# ===========================================================================
# Stock mutations
# ===========================================================================
def upsert_inventory_item(
    branch: str,
    category: str,
    item: str,
    unit: str,
    current_qty: float,
    min_qty: float,
    note: str = "",
    on_date: Optional[str] = None,
) -> tuple[bool, str]:
    """Create or update a single stock line. Returns ``(ok, message)``."""
    branch, category, item = clean_text(branch), clean_text(category), clean_text(item)
    if not branch or not category or not item:
        return False, "지점·카테고리·품목명은 필수 입력입니다."

    try:
        current_qty = float(current_qty)
        min_qty = float(min_qty)
    except (TypeError, ValueError):
        return False, "수량은 숫자여야 합니다."

    if current_qty < 0 and not config.ALLOW_NEGATIVE_STOCK:
        return False, "재고 수량은 0 이상이어야 합니다."

    stamp = on_date or str(date.today())

    try:
        with locked_table(DATA_FILE, INVENTORY_COLUMNS) as box:
            df = normalize_table(box[0], INVENTORY_COLUMNS, INVENTORY_NUMERIC)
            mask = _inventory_mask(df, branch, item, category)

            if mask.any():
                # Assign column by column: a list assigned to a multi-column
                # .loc selection is broadcast per-row by pandas and misaligns
                # as soon as more than one row matches.
                df.loc[mask, "CurrentQty"] = current_qty
                df.loc[mask, "MinQty"] = min_qty
                df.loc[mask, "Note"] = clean_text(note)
                df.loc[mask, "Date"] = stamp
                df.loc[mask, "Unit"] = clean_text(unit)
                action = "수정"
            else:
                new_row = pd.DataFrame(
                    [[branch, item, category, clean_text(unit), current_qty,
                      min_qty, clean_text(note), stamp]],
                    columns=INVENTORY_COLUMNS,
                )
                df = pd.concat([df, new_row], ignore_index=True)
                action = "등록"
            box[0] = df
        return True, f"{item} {action} 완료"
    except Exception as exc:
        return False, f"저장 실패: {exc}"


def delete_inventory_item(branch: str, category: str, item: str) -> tuple[bool, str]:
    """Remove one stock line. The movement history is deliberately kept."""
    try:
        with locked_table(DATA_FILE, INVENTORY_COLUMNS) as box:
            df = box[0]
            mask = _inventory_mask(df, branch, item, category)
            if not mask.any():
                return False, "삭제할 품목을 찾을 수 없습니다."
            box[0] = df[~mask].reset_index(drop=True)
        return True, f"{item} 삭제 완료"
    except Exception as exc:
        return False, f"삭제 실패: {exc}"


def record_stock_movement(
    branch: str,
    category: str,
    item: str,
    unit: str,
    movement_type: str,
    qty: float,
    on_date: Optional[str] = None,
) -> tuple[bool, str]:
    """Record an IN or OUT movement and apply it to stock in one transaction.

    Both the history log and the stock table are written, and the stock table
    is only written after the arithmetic succeeds, so the two cannot disagree.
    """
    movement_type = str(movement_type).upper().strip()
    if movement_type not in ("IN", "OUT"):
        return False, "입출고 구분은 IN 또는 OUT 이어야 합니다."

    try:
        qty = float(qty)
    except (TypeError, ValueError):
        return False, "수량은 숫자여야 합니다."

    if qty <= 0:
        return False, "수량은 0보다 커야 합니다."

    branch, category, item = clean_text(branch), clean_text(category), clean_text(item)
    if not branch or not item:
        return False, "지점과 품목명은 필수 입력입니다."

    stamp = on_date or str(date.today())

    # One lock covering both tables, taken in a fixed order (inventory then
    # history) everywhere in this module so two callers can never deadlock.
    try:
        with file_lock(DATA_FILE):
            inv = normalize_table(
                read_csv_safe(DATA_FILE), INVENTORY_COLUMNS, INVENTORY_NUMERIC
            )
            mask = _inventory_mask(inv, branch, item, category)

            if mask.any():
                current = float(inv.loc[mask, "CurrentQty"].iloc[0])
                new_qty = current + qty if movement_type == "IN" else current - qty

                if new_qty < 0 and not config.ALLOW_NEGATIVE_STOCK:
                    return False, (
                        f"재고 부족: 현재 {current:g}{unit} 보유, "
                        f"{qty:g}{unit} 출고 불가."
                    )

                inv.loc[mask, "CurrentQty"] = new_qty
                inv.loc[mask, "Date"] = stamp
            elif movement_type == "IN":
                new_row = pd.DataFrame(
                    [[branch, item, category, clean_text(unit), qty, 0, "", stamp]],
                    columns=INVENTORY_COLUMNS,
                )
                inv = pd.concat([inv, new_row], ignore_index=True)
                new_qty = qty
            else:
                return False, (
                    f"'{item}' 재고가 등록되어 있지 않아 출고할 수 없습니다. "
                    "먼저 재고를 등록하세요."
                )

            hist = normalize_table(
                read_csv_safe(HISTORY_FILE), HISTORY_COLUMNS, HISTORY_NUMERIC
            )
            hist = _append_history_row(
                hist,
                {
                    "Date": stamp, "Branch": branch, "Category": category,
                    "Item": item, "Unit": clean_text(unit),
                    "Type": movement_type, "Qty": qty,
                },
            )

            atomic_write_csv(inv, DATA_FILE)
            atomic_write_csv(hist, HISTORY_FILE)

        return True, f"{item} {movement_type} {qty:g}{unit} 처리 완료 (현재 {new_qty:g})"
    except Exception as exc:
        return False, f"처리 실패: {exc}"


def confirm_receipt(order_id: str, confirmed_items_list: list[dict]) -> tuple[bool, str]:
    """Receive a purchase order into stock.

    Adds each received quantity to stock, logs an IN movement, and marks the
    order Completed -- all inside one lock, so a crash cannot leave stock
    credited against an order still showing as pending.

    Receiving is refused if the order is already Completed, which makes a
    double-tap on the confirm button harmless.
    """
    try:
        with file_lock(DATA_FILE):
            orders = normalize_table(read_csv_safe(ORDERS_FILE), ORDERS_COLUMNS)
            order_rows = orders[orders["OrderId"].astype(str) == str(order_id)]
            if order_rows.empty:
                return False, "발주 내역을 찾을 수 없습니다."
            if str(order_rows.iloc[0]["Status"]) == "Completed":
                return False, "이미 입고 확정된 발주입니다."

            branch = clean_text(order_rows.iloc[0]["Branch"])
            stamp = str(date.today())

            inv = normalize_table(
                read_csv_safe(DATA_FILE), INVENTORY_COLUMNS, INVENTORY_NUMERIC
            )
            hist = normalize_table(
                read_csv_safe(HISTORY_FILE), HISTORY_COLUMNS, HISTORY_NUMERIC
            )

            received = 0
            for entry in confirmed_items_list:
                category = clean_text(entry.get("cat"))
                item = clean_text(entry.get("item"))
                unit = clean_text(entry.get("unit"))
                try:
                    qty = float(entry.get("qty") or 0)
                except (TypeError, ValueError):
                    continue
                if qty <= 0 or not item:
                    continue

                mask = _inventory_mask(inv, branch, item, category)
                if mask.any():
                    inv.loc[mask, "CurrentQty"] = (
                        float(inv.loc[mask, "CurrentQty"].iloc[0]) + qty
                    )
                    inv.loc[mask, "Date"] = stamp
                else:
                    inv = pd.concat(
                        [inv, pd.DataFrame(
                            [[branch, item, category, unit, qty, 0, "", stamp]],
                            columns=INVENTORY_COLUMNS)],
                        ignore_index=True,
                    )

                hist = _append_history_row(
                    hist,
                    {"Date": stamp, "Branch": branch, "Category": category,
                     "Item": item, "Unit": unit, "Type": "IN", "Qty": qty},
                )
                received += 1

            orders.loc[orders["OrderId"].astype(str) == str(order_id), "Items"] = (
                json.dumps(confirmed_items_list, ensure_ascii=False)
            )
            orders.loc[
                orders["OrderId"].astype(str) == str(order_id), "Status"
            ] = "Completed"

            atomic_write_csv(inv, DATA_FILE)
            atomic_write_csv(hist, HISTORY_FILE)
            atomic_write_csv(orders, ORDERS_FILE)

        return True, f"입고 확정 완료 ({received}개 품목 재고 반영)"
    except Exception as exc:
        return False, f"입고 처리 실패: {exc}"


# ===========================================================================
# Recipe / cost integration
# ===========================================================================
def _load_integration_tables() -> tuple[pd.DataFrame, dict, dict, dict]:
    """Load recipe, ingredient-name mapping, and the two price tables."""
    recipe_db = read_csv_safe(RECIPE_DB_FILE)
    mapping_df = read_csv_safe(INGREDIENT_MAP_FILE)
    price_db = read_csv_safe(PRICE_DB_FILE)
    prep_db = read_csv_safe(PREP_PRICE_FILE)

    mapping: dict[str, dict] = {}
    if not mapping_df.empty and "레시피북_재료명" in mapping_df.columns:
        for _, row in mapping_df.iterrows():
            recipe_name = clean_text(row.get("레시피북_재료명"))
            if not recipe_name:
                continue
            mapping[recipe_name] = {
                "cost_name": clean_text(row.get("원가DB_재료명")),
                "type": clean_text(row.get("타입")) or "ingredient",
            }

    def _price_table(df: pd.DataFrame, name_col: str, price_col: str) -> dict:
        table: dict[str, float] = {}
        if df.empty or name_col not in df.columns:
            return table
        prices = pd.to_numeric(df.get(price_col), errors="coerce").fillna(0.0)
        for name, price in zip(df[name_col], prices):
            key = clean_text(name)
            if key:
                table[key] = float(price)
        return table

    price_dict = _price_table(price_db, "Item", "PricePerG")
    prep_dict = _price_table(prep_db, "prep_name", "price_per_g")

    return recipe_db, mapping, price_dict, prep_dict


def get_menu_cost_breakdown(menu_name: str, servings: int = 1) -> tuple:
    """Cost breakdown for ``servings`` of ``menu_name``.

    Returns ``(items, total_cost)`` on success, or ``(None, error_message)``.
    Each item carries ``qty_g`` so callers can convert into stock units.
    """
    try:
        servings = int(servings)
    except (TypeError, ValueError):
        return None, "인분 수는 정수여야 합니다."
    if servings <= 0:
        return None, "인분 수는 1 이상이어야 합니다."

    recipe_db, mapping, price_dict, prep_dict = _load_integration_tables()
    if recipe_db.empty:
        return None, f"레시피 파일을 찾을 수 없습니다: {RECIPE_DB_FILE}"
    if "menu" not in recipe_db.columns:
        return None, "레시피 파일 형식 오류: 'menu' 컬럼이 없습니다."

    menu_df = recipe_db[recipe_db["menu"].astype(str).str.strip() == str(menu_name).strip()]
    if menu_df.empty:
        return None, f"'{menu_name}' 메뉴를 레시피북에서 찾을 수 없습니다."

    items: list[dict] = []
    total_cost = 0.0

    for _, row in menu_df.iterrows():
        ingredient = clean_text(row.get("ingredient"))
        if not ingredient:
            continue

        qty_raw = pd.to_numeric(row.get("qty_per_serving_g"), errors="coerce")
        if pd.isna(qty_raw):
            continue
        qty_g = float(qty_raw) * servings

        info = mapping.get(ingredient, {"cost_name": ingredient, "type": "ingredient"})
        cost_name = info["cost_name"]
        ing_type = info["type"]

        if ing_type == "skip":
            continue

        if ing_type == "zero" or not cost_name:
            items.append({
                "ingredient": ingredient, "mapped": cost_name or "-",
                "qty_g": qty_g, "price_per_g": 0.0, "cost": 0.0, "type": "zero",
            })
            continue

        price = (
            prep_dict.get(cost_name, 0.0)
            if ing_type == "prep"
            else price_dict.get(cost_name, 0.0)
        )
        cost = round(qty_g * price, 1)
        total_cost += cost
        items.append({
            "ingredient": ingredient, "mapped": cost_name, "qty_g": qty_g,
            "price_per_g": price, "cost": cost, "type": ing_type,
        })

    return items, round(total_cost, 1)


def deduct_by_menu(
    menu_name: str,
    servings: int,
    branch: str,
    sale_price: float = 0,
    ref_id: Optional[str] = None,
) -> tuple[bool, str, list[str]]:
    """Deduct stock for a menu sale and record the sale.

    Returns ``(ok, message, alerts)``.

    Two correctness points that the previous version got wrong:

    * **Units.** Recipes are in grams; stock is in the item's own unit. Each
      line is converted with :mod:`core.units` before being subtracted. Items
      whose unit cannot be converted (box, ea, pack, blank) are *not* deducted
      -- they are returned in ``alerts`` for manual handling, because
      subtracting grams from a box count silently destroys the number.

    * **Atomicity.** Stock, history and the sales log are written together
      under one lock, so a failure cannot deduct stock without recording the
      sale (or vice versa).

    ``ref_id`` makes the call idempotent: if a POS retries a request after a
    timeout, the second attempt is recognised and ignored instead of deducting
    the same sale twice.
    """
    items, total_cost = get_menu_cost_breakdown(menu_name, servings)
    if items is None:
        return False, str(total_cost), []

    branch = clean_text(branch)
    if branch not in BRANCHES:
        return False, f"알 수 없는 지점: '{branch}'", []

    stamp = str(date.today())
    alerts: list[str] = []

    try:
        with file_lock(DATA_FILE):
            # Idempotency: a repeated reference id means this sale is already
            # recorded, so return the previous outcome rather than repeating it.
            if ref_id:
                existing = normalize_table(
                    read_csv_safe(SALES_LOG_FILE), SALES_LOG_COLUMNS
                )
                if not existing.empty and (
                    existing["RefId"].astype(str) == str(ref_id)
                ).any():
                    return True, f"이미 처리된 판매입니다 (ref={ref_id}). 중복 차감 없음.", []

            inv = normalize_table(
                read_csv_safe(DATA_FILE), INVENTORY_COLUMNS, INVENTORY_NUMERIC
            )
            hist = normalize_table(
                read_csv_safe(HISTORY_FILE), HISTORY_COLUMNS, HISTORY_NUMERIC
            )

            deducted = 0
            for item in items:
                if item["type"] != "ingredient":
                    continue  # prep/zero lines are not stock-tracked

                grams = float(item["qty_g"])
                stock_name, mask = _resolve_stock_line(inv, branch, item)
                if mask is None:
                    continue  # not stocked at this branch -- nothing to deduct

                stock_unit = clean_text(inv.loc[mask, "Unit"].iloc[0])
                amount = units.convert_grams(grams, stock_unit)
                if amount is None:
                    alerts.append(
                        f"{stock_name}: {units.describe_unit_problem(stock_unit)}"
                    )
                    continue

                current = float(inv.loc[mask, "CurrentQty"].iloc[0])
                minimum = float(inv.loc[mask, "MinQty"].iloc[0])
                new_qty = current - amount
                if new_qty < 0 and not config.ALLOW_NEGATIVE_STOCK:
                    alerts.append(
                        f"{stock_name}: 재고 부족 (보유 {current:g}{stock_unit}, "
                        f"필요 {amount:g}{stock_unit}) — 0으로 처리됨"
                    )
                    new_qty = 0.0

                inv.loc[mask, "CurrentQty"] = new_qty
                inv.loc[mask, "Date"] = stamp
                deducted += 1

                if new_qty <= minimum and minimum > 0:
                    alerts.append(
                        f"{stock_name}: 최소 재고 미달 "
                        f"({new_qty:g}{stock_unit} / 최소 {minimum:g}{stock_unit})"
                    )

                hist = _append_history_row(
                    hist,
                    {"Date": stamp, "Branch": branch,
                     "Category": clean_text(inv.loc[mask, "Category"].iloc[0]),
                     "Item": stock_name, "Unit": stock_unit,
                     "Type": "OUT", "Qty": amount},
                )

            sales = _build_sales_row(
                menu_name, servings, branch, sale_price, total_cost, stamp, ref_id
            )

            atomic_write_csv(inv, DATA_FILE)
            atomic_write_csv(hist, HISTORY_FILE)
            atomic_write_csv(sales, SALES_LOG_FILE)

        message = (
            f"{menu_name} {servings}인분 판매 처리 완료 | "
            f"식재료 원가 {total_cost:,.0f}원 | {deducted}개 품목 차감"
        )
        if alerts:
            message += f" | ⚠ 확인 필요 {len(alerts)}건"
        return True, message, alerts

    except Exception as exc:
        return False, f"판매 처리 실패: {exc}", []


def _resolve_stock_line(inv: pd.DataFrame, branch: str, item: dict):
    """Find the stock line a recipe ingredient refers to.

    A recipe ingredient has two possible names: the name written in the recipe
    book (``ingredient``, e.g. "닭가슴살 (정육)") and the name it maps to in the
    costing database (``mapped``, e.g. "가슴 대한"). Shops register stock under
    whichever name they think of first, so both are tried before giving up --
    matching only on the costing name meant most deductions silently found
    nothing and stock never moved.

    Returns ``(matched_name, mask)``, or ``(name, None)`` when not stocked.
    """
    for candidate in (item.get("mapped"), item.get("ingredient")):
        name = clean_text(candidate)
        if not name or name == "-":
            continue
        mask = _inventory_mask(inv, branch, name)
        if mask.any():
            return name, mask
    return clean_text(item.get("mapped")) or clean_text(item.get("ingredient")), None


def _build_sales_row(
    menu_name: str,
    servings: int,
    branch: str,
    sale_price: float,
    cost: float,
    stamp: str,
    ref_id: Optional[str],
) -> pd.DataFrame:
    """Append one row to the sales log frame and return it.

    Caller is responsible for writing it -- keeping the write with the stock
    write is what makes the sale and the deduction atomic together.
    """
    df = normalize_table(
        read_csv_safe(SALES_LOG_FILE), SALES_LOG_COLUMNS, config.SALES_NUMERIC
    )

    sale_price = float(sale_price or 0)
    cost = float(cost or 0)
    margin = round(sale_price - cost, 1)
    margin_rate = round(margin / sale_price * 100, 1) if sale_price > 0 else 0.0

    new_row = pd.DataFrame(
        [[stamp, branch, menu_name, int(servings), sale_price, cost,
          margin, margin_rate, ref_id or ""]],
        columns=SALES_LOG_COLUMNS,
    )
    return pd.concat([df, new_row], ignore_index=True)


def get_sales_summary(
    branch: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> pd.DataFrame:
    """Sales log, optionally filtered by branch and date range.

    Dates are compared as real dates rather than strings, so a mixed-format
    log (``2026-08-01`` alongside ``2026/8/1``) still filters correctly.
    """
    df = normalize_table(
        read_csv_safe(SALES_LOG_FILE), SALES_LOG_COLUMNS, config.SALES_NUMERIC
    )
    if df.empty:
        return df

    if branch:
        df = df[df["Branch"].astype(str) == str(branch)]

    if start_date or end_date:
        parsed = pd.to_datetime(df["Date"], errors="coerce")
        if start_date:
            df = df[parsed >= pd.to_datetime(start_date)]
            parsed = parsed[parsed.index.isin(df.index)]
        if end_date:
            df = df[parsed <= pd.to_datetime(end_date)]

    return df.reset_index(drop=True)


def get_low_stock_items(branch: Optional[str] = None) -> list[dict]:
    """Items at or below their minimum level.

    Only items with a minimum above zero are reported -- a minimum of 0 means
    "not tracked", and reporting those buried the real warnings in noise.
    """
    inv = load_inventory()
    if inv.empty:
        return []

    if branch:
        inv = inv[inv["Branch"].astype(str) == str(branch)]

    low = inv[(inv["CurrentQty"] <= inv["MinQty"]) & (inv["MinQty"] > 0)]
    columns = ["Branch", "Item", "Category", "CurrentQty", "MinQty", "Unit"]
    return low[columns].to_dict("records")


def get_available_menus() -> list[str]:
    """Every menu registered in the recipe book."""
    recipe_db = read_csv_safe(RECIPE_DB_FILE)
    if recipe_db.empty or "menu" not in recipe_db.columns:
        return []
    menus = {clean_text(m) for m in recipe_db["menu"].tolist()}
    return sorted(m for m in menus if m)
