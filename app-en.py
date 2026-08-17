"""
Everest Inventory — Streamlit application.

This file is the presentation layer only. Every read and write of inventory
data goes through :mod:`core.logic`, which the POS API server also uses, so
the two can never disagree about what the stock is or where it lives.

v2 kept a second, subtly different copy of the data layer inline here (its own
``robust_read_csv``, ``load_inventory``, ``save_inventory``, item-database
helpers and so on). That duplication is what allowed the UI and the API to
drift apart, and it is why fixes had to be made twice. It is gone.
"""

import base64
import io
import json
import os
import urllib.parse
import uuid
from datetime import date, datetime

import pandas as pd
import streamlit as st

import config
from config import (
    APP_NAME,
    APP_VERSION,
    BASE_DIR,
    BRANCHES,
    DATA_FILE,
    HISTORY_FILE,
    INV_DB,
    INVENTORY_COLUMNS,
    MANUAL_FILE,
    ORDERS_FILE,
    PUR_DB,
    SALES_LOG_FILE,
    SNAPSHOT_DIR,
    STORAGE_MODE,
    TAB_NAMES,
    VENDOR_FILE,
)
from core import units
from core.logic import (
    confirm_receipt,
    deduct_by_menu,
    delete_inventory_item,
    get_all_categories,
    get_all_units,
    get_available_menus,
    get_items_by_category,
    get_low_stock_items,
    get_menu_cost_breakdown,
    get_sales_summary,
    get_unit_for_item,
    get_vendor_for_item,
    load_history,
    load_inventory,
    load_item_db,
    load_orders,
    load_vendor_mapping,
    record_stock_movement,
    save_orders,
    upsert_inventory_item,
)
from core.storage import atomic_write_csv, read_csv_safe, snapshot_file

st.set_page_config(
    page_title=APP_NAME,
    page_icon="🏔",
    layout="wide",
    initial_sidebar_state="collapsed",
)


# ===========================================================================
# Splash screen
# ===========================================================================
def render_splash() -> None:
    """Full-screen entry screen, shown once per browser session."""
    st.markdown(
        """
    <style>
    [data-testid="stSidebar"], .stDeployButton, footer, header {
        display: none !important;
    }
    .splash-container {
        position: fixed; inset: 0;
        display: flex; flex-direction: column;
        justify-content: center; align-items: center;
        text-align: center; color: #ffffff; z-index: 9999;
    }
    .splash-content-box {
        background: rgba(0, 0, 0, 0.6);
        padding: 40px 30px; border-radius: 20px;
        backdrop-filter: blur(5px);
        box-shadow: 0 8px 32px 0 rgba(0, 0, 0, 0.37);
        border: 1px solid rgba(255, 255, 255, 0.18);
        animation: fadeIn 1.5s ease-in-out;
        max-width: 90%;
    }
    .splash-title {
        font-size: clamp(2rem, 6vw, 4rem); line-height: 1.2;
        font-weight: 800; text-shadow: 0 2px 10px rgba(0,0,0,0.5);
        margin-bottom: 1rem; color: #f8fafc; word-break: keep-all;
    }
    .splash-subtitle {
        font-size: 1.3rem; font-weight: 500;
        color: #cbd5e1; margin-bottom: 2rem;
    }
    .tap-hint {
        margin-top: 30px; font-size: 1rem; color: #94a3b8;
        animation: blink 2s infinite; letter-spacing: 1px;
    }
    @keyframes fadeIn {
        0%   { opacity: 0; transform: translateY(20px); }
        100% { opacity: 1; transform: translateY(0); }
    }
    @keyframes blink { 0%, 100% { opacity: 1; } 50% { opacity: 0.5; } }
    div.stButton > button:first-child {
        position: fixed; inset: 0; width: 100vw; height: 100vh;
        z-index: 99999; opacity: 0; cursor: pointer;
    }
    </style>
    """,
        unsafe_allow_html=True,
    )

    background = os.path.join(config.PROJECT_ROOT, "assets", "everest_splash_bg.jpg")
    if os.path.exists(background):
        with open(background, "rb") as handle:
            encoded = base64.b64encode(handle.read()).decode()
        st.markdown(
            f"""<style>.stApp {{
                background-image: url("data:image/jpeg;base64,{encoded}");
                background-size: cover; background-position: center;
                background-attachment: fixed;
            }}</style>""",
            unsafe_allow_html=True,
        )

    st.markdown(
        """
        <div class="splash-container">
            <div class="splash-content-box">
                <div class="splash-title">Everest Restaurant Inventory</div>
                <div class="splash-subtitle">Professional Stock Management System</div>
                <div class="tap-hint">Tap anywhere to start</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if st.button("Enter System", key="splash_btn"):
        st.session_state["splash_shown"] = True
        st.query_params["skip_splash"] = "true"
        st.rerun()

    st.stop()


if "splash_shown" not in st.session_state:
    st.session_state["splash_shown"] = st.query_params.get("skip_splash") == "true"

if not st.session_state["splash_shown"]:
    render_splash()


# ===========================================================================
# Global styling
# ===========================================================================
st.markdown(
    """
<style>
@import url('https://fonts.googleapis.com/css2?family=Outfit:wght@300;400;600&display=swap');

html, body, [class*="css"] { font-family: 'Outfit', sans-serif; color: #e2e8f0; }
.stApp { background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%); }

.block-container { padding-top: 3rem !important; padding-bottom: 1rem !important; }

.header-container {
    display: flex; align-items: center;
    padding: 15px 0; margin-bottom: 20px;
    border-bottom: 2px solid #334155;
}
.title-text {
    font-size: 1.8rem; font-weight: 700;
    background: -webkit-linear-gradient(45deg, #f8fafc, #94a3b8);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
    margin: 0; word-break: keep-all;
}
.subtitle-text { font-size: 0.8rem; color: #94a3b8; margin-top: 2px; }

.stTabs [data-baseweb="tab-list"] { gap: 10px; border-bottom: 1px solid #334155; }
.stTabs [data-baseweb="tab"] {
    height: 40px; border-radius: 8px 8px 0 0;
    background-color: transparent; border: 1px solid transparent;
    color: #94a3b8; font-weight: 500; font-size: 0.9rem;
}
.stTabs [aria-selected="true"] {
    background-color: #1e293b; border: 1px solid #334155;
    border-bottom: none; color: #38bdf8;
}

.stTextInput > div > div > input,
.stSelectbox > div > div > div,
.stNumberInput > div > div > input {
    background-color: #1e293b; color: #f1f5f9;
    border: 1px solid #475569; border-radius: 8px; min-height: 40px;
}
.stButton > button {
    background: linear-gradient(90deg, #3b82f6 0%, #2563eb 100%);
    color: white; border: none; border-radius: 8px;
    padding: 0.4rem 0.8rem; font-weight: 600;
    transition: all 0.3s ease; min-height: 44px;
}
.stButton > button:hover {
    box-shadow: 0 4px 12px rgba(37, 99, 235, 0.4);
    transform: translateY(-2px);
}

@media (max-width: 768px) {
    .stButton > button { min-height: 48px; font-size: 1rem; }
    .stTextInput > div > div > input,
    .stNumberInput > div > div > input {
        min-height: 48px;
        font-size: 16px; /* stops iOS zooming in on focus */
    }
    .title-text { font-size: 1.2rem !important; }
    .subtitle-text { font-size: 0.7rem !important; }
    .stTabs [data-baseweb="tab"] {
        padding: 10px 12px !important; font-size: 0.9rem !important;
        white-space: nowrap !important; line-height: 1.2 !important;
    }
    .block-container {
        padding-top: 2rem !important;
        padding-left: 1rem !important; padding-right: 1rem !important;
    }
}
</style>
""",
    unsafe_allow_html=True,
)


# ===========================================================================
# Authentication
# ===========================================================================
try:
    from utils.security import (
        check_lockout,
        check_session_timeout,
        clear_failed_attempts,
        format_session_time,
        get_session_remaining_time,
        is_using_fallback_password,
        register_failed_attempt,
        verify_password,
    )

    SECURITY_AVAILABLE = True
except ImportError as exc:  # pragma: no cover
    SECURITY_AVAILABLE = False
    SECURITY_IMPORT_ERROR = str(exc)

st.session_state.setdefault("logged_in", False)


def require_login(key_suffix: str) -> bool:
    """Gate a manager-only tab. Returns True when the user may proceed.

    Renders the login form (and any lockout notice) when they may not.
    """
    if not SECURITY_AVAILABLE:
        st.error(
            f"보안 모듈을 불러올 수 없어 관리자 기능이 비활성화되었습니다: "
            f"{SECURITY_IMPORT_ERROR}"
        )
        return False

    if st.session_state["logged_in"]:
        valid, message = check_session_timeout(st.session_state)
        if not valid:
            st.warning(f"⏰ {message}")
            st.rerun()

        remaining = get_session_remaining_time(st.session_state)
        if remaining < 300:
            st.caption(f"⏱️ 세션 만료까지 {format_session_time(remaining)}")
        return True

    locked, seconds_left = check_lockout(st.session_state)
    if locked:
        st.error(f"🔒 로그인이 잠겨 있습니다. {format_session_time(seconds_left)} 후 다시 시도하세요.")
        return False

    st.warning("🔒 관리자 로그인이 필요합니다 (Manager Login Required)")
    if is_using_fallback_password():
        st.info(
            "개발용 기본 비밀번호로 동작 중입니다. 운영 환경에서는 환경변수 "
            "`MANAGER_PASSWORD` 를 반드시 설정하세요."
        )

    password = st.text_input("Password", type="password", key=f"login_pw_{key_suffix}")
    if st.button("Login", key=f"login_btn_{key_suffix}"):
        if verify_password(password):
            st.session_state["logged_in"] = True
            st.session_state["last_activity"] = datetime.now().timestamp()
            clear_failed_attempts(st.session_state)
            st.rerun()
        else:
            _, message = register_failed_attempt(st.session_state)
            st.error(message)
            st.rerun()

    return False


# ===========================================================================
# Shared helpers
# ===========================================================================
@st.cache_data(ttl=30, show_spinner=False)
def cached_categories(file_path: str, _stamp: float) -> list[str]:
    """Categories from an item database. ``_stamp`` busts the cache on edit."""
    return get_all_categories(file_path)


@st.cache_data(ttl=30, show_spinner=False)
def cached_items(file_path: str, category: str, _stamp: float) -> list[str]:
    """Item names within a category."""
    return get_items_by_category(file_path, category)


@st.cache_data(ttl=30, show_spinner=False)
def cached_item_db(file_path: str, _stamp: float) -> list[dict]:
    """Full item database as a list of dicts."""
    return load_item_db(file_path)


def file_stamp(path: str) -> float:
    """Modification time of a file, used as a cache key.

    Keying the caches on mtime means an upload or an edit is reflected
    immediately, while repeated reads within one page render stay cheap.
    """
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0.0


def refresh_data() -> None:
    """Re-read the transactional tables from disk into session state.

    Called on every rerun so that changes made by another branch, or by the
    POS API, appear without the user having to reload the page.
    """
    st.session_state.inventory = load_inventory()
    st.session_state.history = load_history()


def selectbox_with_placeholder(label, options, key, placeholder="— 등록된 항목 없음 —"):
    """A selectbox that degrades gracefully when there is nothing to choose.

    v2 injected a literal "No items" string into the option list, which then
    got saved into the database as if it were a real item name.
    Returns None when there is nothing to select.
    """
    if not options:
        st.selectbox(label, [placeholder], key=key, disabled=True)
        return None
    return st.selectbox(label, options, key=key)


def safe_json_items(raw) -> list[dict]:
    """Parse an order's Items column without letting bad data crash a tab."""
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        return parsed if isinstance(parsed, list) else []
    except (TypeError, ValueError, json.JSONDecodeError):
        return []


refresh_data()


# ===========================================================================
# Header
# ===========================================================================
head_logo, head_body = st.columns([0.5, 9.5])

with head_logo:
    logo_path = os.path.join(config.PROJECT_ROOT, "assets", "logo_circle.png")
    if os.path.exists(logo_path):
        st.image(logo_path, width=50)
    else:
        st.markdown("<div style='font-size:2rem;text-align:center;'>🏔</div>",
                    unsafe_allow_html=True)

with head_body:
    title_col, action_col = st.columns([8, 2])
    with title_col:
        st.markdown(
            f"""
            <div style="display:flex;flex-wrap:wrap;align-items:baseline;gap:10px;">
                <h1 class="title-text">Everest Inventory</h1>
                <p class="subtitle-text" style="margin:0;">
                    Professional Stock Management System · v{APP_VERSION}
                </p>
                <span style="font-size:0.8rem;background:#334155;padding:2px 8px;
                             border-radius:4px;color:#94a3b8;">{STORAGE_MODE}</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with action_col:
        if st.button("🔄 Sync Data", help="최신 데이터를 다시 불러옵니다."):
            st.cache_data.clear()
            st.rerun()

# Configuration problems that will lose data or leave the system open are
# shown on every page rather than buried in server logs.
for warning in config.get_startup_warnings():
    st.warning(f"⚠️ {warning}")

st.markdown("---")


# ===========================================================================
# Low-stock banner
# ===========================================================================
low_stock_rows = get_low_stock_items()
if low_stock_rows:
    st.error(f"⚠️ 최소 재고 미달 품목 {len(low_stock_rows)}건", icon="🚨")
    with st.expander("부족 품목 보기 (View Low Stock Items)"):
        st.dataframe(
            pd.DataFrame(low_stock_rows),
            width="stretch",
            hide_index=True,
        )

tabs = st.tabs(TAB_NAMES)
(tab_register, tab_view, tab_purchase, tab_log, tab_analysis,
 tab_report, tab_data, tab_help, tab_sales) = tabs


# ===========================================================================
# TAB 1 — Register / Edit
# ===========================================================================
with tab_register:
    st.subheader("Register / Edit Inventory (재고 등록 및 수정)")

    inv_stamp = file_stamp(INV_DB)
    categories = cached_categories(INV_DB, inv_stamp)

    if not categories:
        st.info(
            "품목 데이터베이스가 비어 있습니다. "
            "**💾 Data Management** 탭에서 품목 목록을 먼저 업로드하세요."
        )
    else:
        col_date, col_where, col_item, col_qty = st.columns(4)

        with col_date:
            entry_date = st.date_input("📅 Date", value=date.today(), key="reg_date")
        with col_where:
            branch = st.selectbox("Branch", BRANCHES, key="reg_branch")
            category = st.selectbox("Category", categories, key="reg_category")

        with col_item:
            entry_mode = st.radio(
                "Item Input", ["Select from list", "Type manually"], key="reg_mode"
            )
            if entry_mode == "Select from list":
                item = selectbox_with_placeholder(
                    "Item name",
                    cached_items(INV_DB, category, inv_stamp),
                    key="reg_item",
                )
            else:
                item = st.text_input("Item name", key="reg_item_manual").strip()

            unit_options = [""] + get_all_units(INV_DB)
            auto_unit = (
                get_unit_for_item(INV_DB, category, item)
                if item and entry_mode == "Select from list"
                else ""
            )
            # Reset the unit selection whenever the item changes, so the unit
            # shown always belongs to the item currently selected.
            if st.session_state.get("_last_reg_item") != (category, item):
                st.session_state["reg_unit"] = (
                    auto_unit if auto_unit in unit_options else ""
                )
                st.session_state["_last_reg_item"] = (category, item)

            unit = st.selectbox(
                "Unit",
                unit_options,
                index=unit_options.index(st.session_state.get("reg_unit", ""))
                if st.session_state.get("reg_unit", "") in unit_options
                else 0,
                key="reg_unit",
                help="kg·g·L·mL 로 등록하면 판매 시 자동 차감됩니다. "
                     "box·ea 는 자동 차감되지 않습니다.",
            )

        inventory = st.session_state.inventory
        existing = inventory[
            (inventory["Branch"] == branch)
            & (inventory["Category"] == category)
            & (inventory["Item"] == item)
        ] if item else inventory.iloc[0:0]
        is_update = not existing.empty

        # Load the stored values when the selection changes.
        selection_key = f"{branch}|{category}|{item}"
        if st.session_state.get("_last_reg_key") != selection_key:
            if is_update:
                row = existing.iloc[0]
                st.session_state["reg_qty"] = float(row["CurrentQty"])
                st.session_state["reg_min"] = float(row["MinQty"])
                st.session_state["reg_note"] = str(row["Note"])
            else:
                st.session_state["reg_qty"] = 0.0
                st.session_state["reg_min"] = 0.0
                st.session_state["reg_note"] = ""
            st.session_state["_last_reg_key"] = selection_key

        with col_qty:
            qty = st.number_input("Current Quantity", min_value=0.0, step=1.0,
                                  key="reg_qty")
            min_qty = st.number_input("Minimum Required", min_value=0.0, step=1.0,
                                      key="reg_min")
            note = st.text_input("Note", key="reg_note")

        if item and unit and not units.grams_per_unit(unit):
            st.caption(
                f"ℹ️ 단위 '{unit}' 은(는) 판매 시 자동 차감되지 않습니다 — "
                "입출고 탭에서 수동으로 관리하세요."
            )

        save_col, delete_col = st.columns(2)
        with save_col:
            label = "💾 Update Inventory" if is_update else "💾 Register New"
            if st.button(label, key="reg_save", disabled=not item):
                ok, message = upsert_inventory_item(
                    branch, category, item, unit, qty, min_qty, note, str(entry_date)
                )
                if ok:
                    st.success(message)
                    refresh_data()
                    st.rerun()
                else:
                    st.error(message)

        with delete_col:
            if is_update:
                confirm_delete = st.checkbox("삭제 확인", key="reg_del_confirm")
                if st.button("🗑 Delete Item", key="reg_delete", type="primary",
                             disabled=not confirm_delete):
                    ok, message = delete_inventory_item(branch, category, item)
                    if ok:
                        st.warning(message)
                        st.session_state["_last_reg_key"] = None
                        refresh_data()
                        st.rerun()
                    else:
                        st.error(message)


# ===========================================================================
# TAB 2 — View / Print
# ===========================================================================
with tab_view:
    st.subheader("View / Print Inventory (재고 조회 및 출력)")

    view_df = st.session_state.inventory.copy()

    if view_df.empty:
        st.info("등록된 재고가 없습니다.")
    else:
        # v2 defaulted this filter to *today* and applied it unconditionally,
        # so the tab looked empty unless an item happened to be edited today
        # -- users reasonably concluded their data had been lost.
        filter_col1, filter_col2, filter_col3, filter_col4 = st.columns(4)

        with filter_col1:
            use_date_filter = st.checkbox("날짜로 필터", key="view_use_date")
            if use_date_filter:
                date_range = st.date_input(
                    "기간 (Date range)",
                    value=(date.today(), date.today()),
                    key="view_date_range",
                )
                if isinstance(date_range, tuple) and len(date_range) == 2:
                    stamps = pd.to_datetime(view_df["Date"], errors="coerce")
                    view_df = view_df[
                        (stamps >= pd.to_datetime(date_range[0]))
                        & (stamps <= pd.to_datetime(date_range[1]))
                    ]

        with filter_col2:
            branch_filter = st.selectbox("Branch", ["All"] + BRANCHES,
                                         key="view_branch")
            if branch_filter != "All":
                view_df = view_df[view_df["Branch"] == branch_filter]

        with filter_col3:
            available_cats = sorted({str(c) for c in view_df["Category"] if str(c).strip()})
            category_filter = st.selectbox("Category", ["All"] + available_cats,
                                           key="view_category")
            if category_filter != "All":
                view_df = view_df[view_df["Category"] == category_filter]

        with filter_col4:
            available_items = sorted({str(i) for i in view_df["Item"] if str(i).strip()})
            item_filter = st.selectbox("Item", ["All"] + available_items,
                                       key="view_item")
            if item_filter != "All":
                view_df = view_df[view_df["Item"] == item_filter]

        only_low = st.checkbox("최소 재고 미달만 보기", key="view_only_low")
        if only_low:
            view_df = view_df[
                (view_df["CurrentQty"] <= view_df["MinQty"]) & (view_df["MinQty"] > 0)
            ]

        st.caption(f"{len(view_df)}개 품목 / 전체 {len(st.session_state.inventory)}개")
        st.dataframe(view_df, width="stretch", hide_index=True)

        download_col1, download_col2 = st.columns(2)
        with download_col1:
            st.download_button(
                "🖨 Download Printable HTML",
                data=(
                    "<html><head><meta charset='utf-8'>"
                    "<style>body{font-family:sans-serif}"
                    "table{border-collapse:collapse;width:100%}"
                    "th,td{border:1px solid #999;padding:6px;text-align:left}"
                    "th{background:#eee}</style></head><body>"
                    f"<h2>Everest Inventory — {date.today()}</h2>"
                    f"{view_df.to_html(index=False)}</body></html>"
                ),
                file_name=f"inventory_{date.today()}.html",
                mime="text/html",
                key="view_html",
            )
        with download_col2:
            st.download_button(
                "⬇ Download CSV",
                data=view_df.to_csv(index=False).encode("utf-8-sig"),
                file_name=f"inventory_{date.today()}.csv",
                mime="text/csv",
                key="view_csv",
            )


# ===========================================================================
# TAB 3 — Purchase
# ===========================================================================
with tab_purchase:
    st.subheader("🛒 Item Purchase (품목 구매)")
    st.info("구매할 품목의 수량을 입력하면 구매처별로 정리하여 문자를 보낼 수 있습니다.")

    pur_stamp = file_stamp(PUR_DB)
    vendor_map = load_vendor_mapping()
    purchase_items = cached_item_db(PUR_DB, pur_stamp)
    unit_lookup = {(e["category"], e["item"]): e["unit"] for e in purchase_items}

    st.session_state.setdefault("purchase_cart", {})

    order_col1, order_col2 = st.columns(2)
    with order_col1:
        purchase_date = st.date_input("날짜 (Date)", value=date.today(), key="pur_date")
    with order_col2:
        purchase_branch = st.selectbox("지점 (Branch)", BRANCHES, key="pur_branch")

    st.markdown("---")

    if not purchase_items:
        st.warning("구매용 품목이 등록되지 않았습니다. Data Management 탭에서 업로드하세요.")
    else:
        select_col, summary_col = st.columns([4, 6])

        with select_col:
            st.markdown("### 1. Select Items")
            purchase_categories = sorted({e["category"] for e in purchase_items})
            chosen_category = st.selectbox(
                "Category", ["All"] + purchase_categories, key="pur_category"
            )
            search_term = st.text_input(
                "🔎 품목 검색", key="pur_search",
                placeholder="품목명 일부를 입력하세요",
            ).strip()

            visible = [
                entry for entry in purchase_items
                if (chosen_category == "All" or entry["category"] == chosen_category)
                and (not search_term or search_term.lower() in entry["item"].lower())
            ]

            # A long unfiltered list renders two widgets per row and makes the
            # page crawl on a phone. Cap it and tell the user how to narrow.
            PAGE_LIMIT = 60
            if len(visible) > PAGE_LIMIT:
                st.caption(
                    f"{len(visible)}개 중 {PAGE_LIMIT}개만 표시합니다. "
                    "카테고리나 검색어로 범위를 좁혀 주세요."
                )
                visible = visible[:PAGE_LIMIT]

            for entry in visible:
                cart_key = (entry["category"], entry["item"])
                in_cart_qty = st.session_state.purchase_cart.get(cart_key, 0.0)

                name_col, qty_col, add_col = st.columns([5, 3, 2])
                with name_col:
                    if in_cart_qty:
                        st.markdown(
                            f"**{entry['item']}** ({entry['unit']}) "
                            f"<span style='color:#4ade80;background:#064e3b;"
                            f"padding:2px 6px;border-radius:4px;'>"
                            f"✅ {in_cart_qty:g}</span>",
                            unsafe_allow_html=True,
                        )
                    else:
                        st.write(f"**{entry['item']}** ({entry['unit']})")

                # The widget key includes the item identity rather than a loop
                # index, so filtering the list cannot carry a typed quantity
                # over to a different item.
                widget_id = f"pur_qty_{entry['category']}_{entry['item']}"
                with qty_col:
                    typed_qty = st.number_input(
                        "Qty", min_value=0.0, step=1.0, value=float(in_cart_qty),
                        key=widget_id, label_visibility="collapsed",
                    )
                with add_col:
                    if st.button("Done", key=f"pur_add_{widget_id}",
                                 width="stretch"):
                        if typed_qty > 0:
                            st.session_state.purchase_cart[cart_key] = typed_qty
                            st.toast(f"✅ {entry['item']} {typed_qty:g} 담김", icon="🛒")
                        else:
                            st.session_state.purchase_cart.pop(cart_key, None)
                            st.toast(f"🗑 {entry['item']} 제거됨", icon="🗑")
                        st.rerun()

            st.write("---")
            if st.button("🗑 Reset All", key="pur_reset", width="stretch"):
                st.session_state.purchase_cart = {}
                st.rerun()

        with summary_col:
            st.markdown("### 2. Purchase Summary & SMS")
            cart = {k: v for k, v in st.session_state.purchase_cart.items() if v > 0}

            if not cart:
                st.warning("선택된 품목이 없습니다.")
            else:
                vendor_groups: dict[str, dict] = {}
                for (cat, item_name), qty in cart.items():
                    info = get_vendor_for_item(vendor_map, cat, item_name)
                    vendor = info["vendor"] or f"미지정 (Unknown) - {cat}"
                    vendor_groups.setdefault(vendor, {"phone": info["phone"],
                                                      "items": []})
                    vendor_groups[vendor]["items"].append({
                        "cat": cat, "item": item_name, "qty": qty,
                        "unit": unit_lookup.get((cat, item_name), ""),
                    })

                for vendor, group in vendor_groups.items():
                    with st.expander(f"📦 {vendor} ({group['phone']})", expanded=True):
                        for position, line in enumerate(group["items"]):
                            line_col, remove_col = st.columns([8, 2])
                            with line_col:
                                st.write(
                                    f"• **{line['item']}**: {line['qty']:g} {line['unit']}"
                                )
                            with remove_col:
                                if st.button("❌", key=f"pur_rm_{vendor}_{position}"):
                                    st.session_state.purchase_cart.pop(
                                        (line["cat"], line["item"]), None
                                    )
                                    st.rerun()

                        message_lines = [
                            "[Everest 구매요청]",
                            f"📅 {purchase_date}",
                            f"🏢 {purchase_branch}",
                            "",
                            "✅ 주문 품목:",
                            *[f"- {l['item']} ({l['qty']:g}{l['unit']})"
                              for l in group["items"]],
                            "",
                            "확인 부탁드립니다.",
                        ]
                        sms_body = "\n".join(message_lines)
                        sms_link = (
                            f"sms:{group['phone']}"
                            f"?body={urllib.parse.quote(sms_body)}"
                        )

                        with st.expander("📋 메시지 미리보기", expanded=False):
                            st.text_area("Copy Text", value=sms_body, height=170,
                                         key=f"pur_sms_{vendor}")

                        if st.button("💾 발주 저장 (Save Order)",
                                     key=f"pur_save_{vendor}", type="primary",
                                     width="stretch"):
                            orders = load_orders()
                            new_order = pd.DataFrame([{
                                "OrderId": str(uuid.uuid4()),
                                "Date": str(purchase_date),
                                "Branch": purchase_branch,
                                "Vendor": vendor,
                                "Items": json.dumps(group["items"],
                                                    ensure_ascii=False),
                                "Status": "Pending",
                                "CreatedDate": str(datetime.now()),
                            }])
                            save_orders(pd.concat([orders, new_order],
                                                  ignore_index=True))
                            for line in group["items"]:
                                st.session_state.purchase_cart.pop(
                                    (line["cat"], line["item"]), None
                                )
                            st.success(f"✅ {vendor} 발주가 저장되었습니다.")
                            st.rerun()

                        # A plain link, not a meta-refresh. v2 redirected the
                        # whole page to the sms: URL, which on desktop and on
                        # some mobile browsers navigated away from the app and
                        # lost the rest of the cart.
                        st.markdown(
                            f'<a href="{sms_link}" target="_blank" '
                            f'style="display:block;text-align:center;'
                            f'background:#10b981;color:white;padding:10px;'
                            f'border-radius:8px;text-decoration:none;'
                            f'font-weight:600;margin-top:8px;">'
                            f'📲 문자 보내기 (Open SMS App)</a>',
                            unsafe_allow_html=True,
                        )

    # ---- Order status & receiving --------------------------------------
    st.markdown("---")
    st.subheader("3. Order Status (발주 현황 및 입고 처리)")
    st.info("도착한 물품 수량을 확인하고 '입고 확정'을 누르면 재고에 자동 반영됩니다.")

    orders_df = load_orders()
    st.session_state.setdefault("freshly_confirmed", [])

    if orders_df.empty:
        st.write("발주 내역이 없습니다.")
    else:
        visible_orders = orders_df[
            (orders_df["Status"] == "Pending")
            | (orders_df["OrderId"].isin(st.session_state.freshly_confirmed))
        ].sort_values("CreatedDate", ascending=False)

        if visible_orders.empty:
            st.write("대기 중인 발주 내역이 없습니다.")

        for _, order in visible_orders.iterrows():
            order_id = str(order["OrderId"])
            order_items = safe_json_items(order["Items"])

            if not order_items:
                st.warning(
                    f"발주 {order_id[:8]} 의 품목 정보를 읽을 수 없습니다. "
                    "데이터가 손상되었을 수 있습니다."
                )
                continue

            header = f"📅 {order['Date']} | 🏢 {order['Branch']} | 🚚 {order['Vendor']}"
            with st.status(header, expanded=False):
                items_df = pd.DataFrame(order_items).rename(
                    columns={"item": "Item", "qty": "Qty",
                             "unit": "Unit", "cat": "Category"}
                )
                for column in ("Category", "Item", "Qty", "Unit"):
                    if column not in items_df.columns:
                        items_df[column] = ""
                items_df = items_df[["Category", "Item", "Qty", "Unit"]]

                already_received = order["Status"] == "Completed"

                st.write("▼ 실제 수령 수량을 수정한 뒤 '입고 확정'을 누르세요.")
                edited = st.data_editor(
                    items_df,
                    column_config={
                        "Qty": st.column_config.NumberColumn(
                            "Receipt Qty", min_value=0.0, step=0.5, format="%.1f"
                        ),
                        "Item": st.column_config.TextColumn("Item", disabled=True),
                        "Unit": st.column_config.TextColumn("Unit", disabled=True),
                        "Category": st.column_config.TextColumn("Category",
                                                                disabled=True),
                    },
                    width="stretch",
                    key=f"pur_editor_{order_id}",
                    num_rows="fixed",
                    disabled=already_received,
                )

                if already_received:
                    st.success("✅ 이미 입고 확정된 항목입니다.")
                elif st.button("📥 Confirm Receipt (입고 확정)",
                               key=f"pur_confirm_{order_id}", type="primary",
                               width="stretch"):
                    received = [
                        {"cat": row["Category"], "item": row["Item"],
                         "qty": float(row["Qty"] or 0), "unit": row["Unit"]}
                        for _, row in edited.iterrows()
                    ]
                    ok, message = confirm_receipt(order_id, received)
                    if ok:
                        st.session_state.freshly_confirmed.append(order_id)
                        st.balloons()
                        st.success(message)
                        refresh_data()
                        st.rerun()
                    else:
                        st.error(message)

                st.write("---")
                st.markdown("##### 📸 거래명세서 전송 (Send Transaction Statement)")

                if not config.DRIVE_FOLDER_ID:
                    st.caption(
                        "환경변수 `DRIVE_FOLDER_ID` 가 설정되지 않아 "
                        "명세서 전송이 비활성화되어 있습니다."
                    )
                else:
                    receipt = st.file_uploader(
                        "📸 명세서 촬영 / 업로드",
                        type=["png", "jpg", "jpeg"],
                        key=f"pur_receipt_{order_id}",
                    )
                    if receipt is not None:
                        if st.session_state.get(f"uploaded_{order_id}"):
                            st.success("✅ 이미 전송된 명세서입니다.")
                        else:
                            with st.spinner("☁️ 본사로 전송 중..."):
                                try:
                                    # v2 imported this as `from drive_utils import ...`
                                    # while the module lives in utils/, so this
                                    # feature raised ImportError every time.
                                    from utils.drive_utils import upload_file_to_drive

                                    receipt.seek(0)
                                    file_name = (
                                        f"{str(order['Date']).replace('-', '')}_"
                                        f"{order['Branch']}_{order['Vendor']}_"
                                        f"{order_id[:4]}.jpg"
                                    )
                                    file_id = upload_file_to_drive(
                                        receipt, file_name, config.DRIVE_FOLDER_ID
                                    )
                                except Exception as exc:
                                    file_id = None
                                    st.error(f"전송 오류: {exc}")

                            if file_id:
                                st.session_state[f"uploaded_{order_id}"] = True
                                st.success("✅ 전송 완료!")
                            else:
                                st.error("❌ 전송 실패")

    with st.expander("📜 입고 완료 내역 (Completed Orders)", expanded=False):
        completed = orders_df[orders_df["Status"] == "Completed"] \
            .sort_values("CreatedDate", ascending=False) if not orders_df.empty \
            else pd.DataFrame()

        if completed.empty:
            st.info("완료된 발주가 없습니다.")
        else:
            st.write(f"총 {len(completed)}건")
            for _, order in completed.head(50).iterrows():
                st.markdown(
                    f"**{order['Date']} | {order['Branch']} | {order['Vendor']}**"
                )
                lines = safe_json_items(order["Items"])
                if lines:
                    line_df = pd.DataFrame(lines).rename(
                        columns={"item": "Item", "qty": "Qty",
                                 "unit": "Unit", "cat": "Category"}
                    )
                    st.dataframe(line_df, width="stretch", hide_index=True)
                st.divider()


# ===========================================================================
# TAB 4 — IN / OUT Log
# ===========================================================================
with tab_log:
    st.subheader("Stock IN / OUT Log (입출고 기록)")

    inv_stamp = file_stamp(INV_DB)
    log_categories = cached_categories(INV_DB, inv_stamp)

    if not log_categories:
        st.info("품목 데이터베이스가 비어 있습니다. Data Management 탭에서 업로드하세요.")
    else:
        when_col, what_col, how_col = st.columns(3)

        with when_col:
            movement_date = st.date_input("Date", value=date.today(), key="log_date")
            # NOTE: this key was `log_branch` in v2 and collided with the Sales
            # tab's branch filter, raising DuplicateWidgetID and taking the
            # whole app down. Every key in this file is now tab-prefixed.
            movement_branch = st.selectbox("Branch", BRANCHES, key="log_branch_io")

        with what_col:
            movement_category = st.selectbox("Category", log_categories,
                                             key="log_category")
            movement_item = selectbox_with_placeholder(
                "Item",
                cached_items(INV_DB, movement_category, inv_stamp),
                key="log_item",
            )

        with how_col:
            movement_unit = (
                get_unit_for_item(INV_DB, movement_category, movement_item)
                if movement_item else ""
            )
            st.write(f"Unit: **{movement_unit or '-'}**")

            inventory = st.session_state.inventory
            match = inventory[
                (inventory["Branch"] == movement_branch)
                & (inventory["Category"] == movement_category)
                & (inventory["Item"] == movement_item)
            ] if movement_item else inventory.iloc[0:0]
            on_hand = float(match.iloc[0]["CurrentQty"]) if not match.empty else 0.0

            st.metric("Current Stock (현재 재고)", f"{on_hand:g} {movement_unit}")
            movement_type = st.selectbox("Type", ["IN", "OUT"], key="log_type")
            movement_qty = st.number_input("Quantity", min_value=0.0, step=1.0,
                                           key="log_qty")

        if st.button("📥 Record IN / OUT", key="log_submit",
                     disabled=not movement_item):
            ok, message = record_stock_movement(
                movement_branch, movement_category, movement_item, movement_unit,
                movement_type, movement_qty, str(movement_date),
            )
            if ok:
                st.success(message)
                refresh_data()
                st.rerun()
            else:
                st.error(message)

    st.markdown("### Recent Stock Movements (최근 입출고)")
    history = st.session_state.history
    if history.empty:
        st.info("입출고 기록이 없습니다.")
    else:
        st.dataframe(
            history.tail(50).iloc[::-1],
            width="stretch",
            hide_index=True,
        )


# ===========================================================================
# TAB 5 — Usage Analysis
# ===========================================================================
with tab_analysis:
    st.subheader("Usage Analysis (사용량 분석)")

    if require_login("analysis"):
        history = st.session_state.history.copy()

        if history.empty:
            st.info("분석할 입출고 기록이 없습니다.")
        else:
            # errors="coerce" -- a single malformed date used to raise and take
            # the whole tab down.
            history["DateObj"] = pd.to_datetime(history["Date"], errors="coerce")
            history = history.dropna(subset=["DateObj"])

            if history.empty:
                st.warning("유효한 날짜가 있는 기록이 없습니다.")
            else:
                filter_col1, filter_col2, filter_col3 = st.columns(3)
                with filter_col1:
                    branch_choice = st.selectbox("Branch", ["All"] + BRANCHES,
                                                 key="ana_branch")
                with filter_col2:
                    categories_present = sorted(
                        {str(c) for c in history["Category"] if str(c).strip()}
                    )
                    category_choice = st.selectbox("Category",
                                                   ["All"] + categories_present,
                                                   key="ana_category")
                with filter_col3:
                    years = sorted(history["DateObj"].dt.year.unique())
                    year_choice = st.selectbox("Year", years, index=len(years) - 1,
                                               key="ana_year")
                    month_choice = st.selectbox(
                        "Month", list(range(1, 13)),
                        index=min(datetime.now().month - 1, 11), key="ana_month",
                    )

                selector = (
                    (history["DateObj"].dt.year == year_choice)
                    & (history["DateObj"].dt.month == month_choice)
                )
                if branch_choice != "All":
                    selector &= history["Branch"] == branch_choice
                if category_choice != "All":
                    selector &= history["Category"] == category_choice

                period = history[selector]
                outgoing = period[period["Type"] == "OUT"]

                if outgoing.empty:
                    st.info("선택한 조건에 해당하는 출고 데이터가 없습니다.")
                else:
                    total_col1, total_col2 = st.columns(2)
                    total_col1.metric("출고 건수", f"{len(outgoing)}건")
                    total_col2.metric("품목 수", f"{outgoing['Item'].nunique()}개")

                    st.markdown("#### Top Used Items (출고량 기준)")
                    by_item = (
                        outgoing.groupby(["Branch", "Category", "Item", "Unit"])["Qty"]
                        .sum().reset_index().sort_values("Qty", ascending=False)
                    )
                    st.dataframe(by_item.head(20), width="stretch",
                                 hide_index=True)

                    st.markdown("#### Category Usage (카테고리별 출고량)")
                    by_category = (
                        outgoing.groupby(["Branch", "Category"])["Qty"]
                        .sum().reset_index().sort_values("Qty", ascending=False)
                    )
                    st.dataframe(by_category, width="stretch",
                                 hide_index=True)

                    st.download_button(
                        "⬇ 분석 결과 다운로드 (CSV)",
                        data=by_item.to_csv(index=False).encode("utf-8-sig"),
                        file_name=f"usage_{year_choice}_{month_choice:02d}.csv",
                        mime="text/csv",
                        key="ana_download",
                    )


# ===========================================================================
# TAB 6 — Monthly Report
# ===========================================================================
with tab_report:
    st.subheader("📄 Monthly Stock Report (월간 보고서)")

    if require_login("report"):
        report_col1, report_col2 = st.columns(2)
        with report_col1:
            report_year = st.number_input("Year", min_value=2020, max_value=2100,
                                          value=datetime.now().year, step=1,
                                          key="rep_year")
        with report_col2:
            report_month = st.number_input("Month", min_value=1, max_value=12,
                                           value=datetime.now().month, step=1,
                                           key="rep_month")

        if st.button("Generate Monthly Report", key="rep_generate"):
            inventory = st.session_state.inventory.copy()
            history = st.session_state.history.copy()

            inventory["DateObj"] = pd.to_datetime(inventory["Date"], errors="coerce")
            history["DateObj"] = pd.to_datetime(history["Date"], errors="coerce")

            month_inventory = inventory[
                (inventory["DateObj"].dt.year == report_year)
                & (inventory["DateObj"].dt.month == report_month)
            ].drop(columns=["DateObj"])

            month_history = history[
                (history["DateObj"].dt.year == report_year)
                & (history["DateObj"].dt.month == report_month)
            ].drop(columns=["DateObj"])

            usage = pd.DataFrame()
            if not month_history.empty:
                outgoing = month_history[month_history["Type"] == "OUT"]
                if not outgoing.empty:
                    usage = (
                        outgoing.groupby(["Branch", "Category", "Item"])["Qty"]
                        .sum().reset_index().sort_values("Qty", ascending=False)
                    )

            if month_inventory.empty and month_history.empty:
                st.warning(f"{report_year}년 {report_month}월 데이터가 없습니다.")
            else:
                st.success(
                    f"재고 {len(month_inventory)}건 · 입출고 {len(month_history)}건"
                )

                try:
                    excel_buffer = io.BytesIO()
                    with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
                        # A sheet must have at least a header row, otherwise
                        # Excel reports the whole file as corrupt.
                        (month_inventory if not month_inventory.empty
                         else pd.DataFrame(columns=INVENTORY_COLUMNS)).to_excel(
                            writer, sheet_name="Inventory", index=False)
                        (month_history if not month_history.empty
                         else pd.DataFrame(columns=config.HISTORY_COLUMNS)).to_excel(
                            writer, sheet_name="IN_OUT_History", index=False)
                        if not usage.empty:
                            usage.to_excel(writer, sheet_name="Usage_TOP",
                                           index=False)
                    excel_buffer.seek(0)

                    st.download_button(
                        "⬇ Download Excel Report",
                        data=excel_buffer,
                        file_name=(
                            f"Everest_Report_{report_year}_{report_month:02d}.xlsx"
                        ),
                        mime=("application/vnd.openxmlformats-officedocument"
                              ".spreadsheetml.sheet"),
                        key="rep_excel",
                    )
                except ImportError:
                    # Fall back to CSV rather than losing the report entirely.
                    st.info("openpyxl 미설치로 CSV 형식으로 제공합니다.")
                    st.download_button(
                        "⬇ Download CSV (IN/OUT History)",
                        data=month_history.to_csv(index=False).encode("utf-8-sig"),
                        file_name=(
                            f"Everest_Report_{report_year}_{report_month:02d}.csv"
                        ),
                        mime="text/csv",
                        key="rep_csv",
                    )

                try:
                    from reportlab.lib.pagesizes import A4
                    from reportlab.pdfgen import canvas

                    pdf_buffer = io.BytesIO()
                    page = canvas.Canvas(pdf_buffer, pagesize=A4)
                    text = page.beginText(40, 800)
                    text.setFont("Helvetica", 11)
                    text.textLine(
                        f"Everest Monthly Stock Report - "
                        f"{report_year}-{report_month:02d}"
                    )
                    text.textLine("")
                    text.textLine(f"Inventory rows: {len(month_inventory)}")
                    text.textLine(f"IN/OUT records: {len(month_history)}")
                    text.textLine("")

                    if not usage.empty:
                        text.textLine("Top Used Items (OUT):")
                        for _, row in usage.head(10).iterrows():
                            # The built-in Helvetica font has no Korean glyphs,
                            # so non-ASCII names are transliterated rather than
                            # silently drawn as blank boxes.
                            name = str(row["Item"]).encode("ascii", "replace").decode()
                            text.textLine(f"- {row['Branch']} / {name}: {row['Qty']:g}")
                        text.textLine("")
                        text.textLine(
                            "(Korean item names appear as '?' in this PDF summary;"
                        )
                        text.textLine(" use the Excel report for full names.)")
                    else:
                        text.textLine("No OUT records this month.")

                    page.drawText(text)
                    page.showPage()
                    page.save()
                    pdf_buffer.seek(0)

                    st.download_button(
                        "⬇ Download PDF Summary",
                        data=pdf_buffer,
                        file_name=(
                            f"Everest_Report_{report_year}_{report_month:02d}.pdf"
                        ),
                        mime="application/pdf",
                        key="rep_pdf",
                    )
                except ImportError:
                    st.info("PDF 생성을 위해 requirements.txt 의 'reportlab' 이 필요합니다.")
                except Exception as exc:
                    st.warning(f"PDF 생성 실패: {exc} (엑셀 보고서는 정상입니다)")


# ===========================================================================
# TAB 7 — Data Management
# ===========================================================================
with tab_data:
    st.subheader("💾 Data Management / Settings")

    if require_login("data"):
        st.markdown("### ⚙️ System Configuration")

        if config.IS_PERSISTENT:
            st.success(f"✅ 영구 저장소 연결됨: `{BASE_DIR}`")
        else:
            st.error(
                f"⚠️ 임시 저장소 사용 중: `{BASE_DIR}` — "
                "클라우드에서는 재시작 시 데이터가 사라집니다."
            )

        st.write("---")

        # ---- Backup & restore ------------------------------------------
        try:
            from utils.backup import (
                cleanup_old_backups,
                create_backup,
                get_backup_stats,
                list_backups,
                restore_from_backup,
            )

            BACKUP_AVAILABLE = True
        except ImportError:
            BACKUP_AVAILABLE = False

        if BACKUP_AVAILABLE:
            st.markdown("### 💾 Backup & Restore (백업 및 복원)")
            backup_col1, backup_col2 = st.columns(2)

            with backup_col1:
                if st.button("📦 지금 백업 (Create Backup)", type="primary",
                             width="stretch"):
                    ok, message = create_backup(BASE_DIR, config.get_all_file_paths())
                    (st.success if ok else st.error)(message)

                if st.button(
                    f"🗑️ {config.BACKUP_RETENTION_DAYS}일 이상 된 백업 삭제",
                    width="stretch",
                ):
                    ok, message = cleanup_old_backups(
                        BASE_DIR, retention_days=config.BACKUP_RETENTION_DAYS
                    )
                    (st.info if ok else st.error)(message)

            with backup_col2:
                stats = get_backup_stats(BASE_DIR)
                if stats["total_backups"]:
                    st.metric("Total Backups", stats["total_backups"])
                    st.metric("Total Size", f"{stats['total_size_mb']} MB")
                    st.caption(
                        f"최신: {stats['newest_date'].strftime('%Y-%m-%d %H:%M')}"
                    )
                else:
                    st.info("아직 백업이 없습니다.")

            with st.expander("🔄 백업에서 복원 (Restore)"):
                backups = list_backups(BASE_DIR)
                if not backups:
                    st.info("백업 파일이 없습니다.")
                else:
                    options = {
                        f"{b['name']} ({b['size_mb']} MB)": b["path"] for b in backups
                    }
                    chosen = st.selectbox("Select Backup", list(options),
                                          key="data_restore_pick")
                    st.warning("⚠️ 복원하면 현재 데이터가 덮어씌워집니다.")
                    confirm_restore = st.text_input(
                        "복원하려면 RESTORE 를 입력하세요", key="data_restore_confirm"
                    )
                    if st.button("🔄 Restore Selected Backup", type="primary",
                                 disabled=confirm_restore != "RESTORE"):
                        # Snapshot the live files first, so a restore of the
                        # wrong backup is itself recoverable.
                        for path in config.get_all_file_paths():
                            snapshot_file(path, SNAPSHOT_DIR)
                        ok, message = restore_from_backup(options[chosen], BASE_DIR)
                        if ok:
                            st.success(message)
                            st.cache_data.clear()
                            st.rerun()
                        else:
                            st.error(message)

            st.write("---")

        # ---- Current data status ---------------------------------------
        st.markdown("### 📊 Current Data Status")
        status_rows = []
        for label, path in [
            ("Inventory Items DB", INV_DB),
            ("Purchase Items DB", PUR_DB),
            ("Vendor Mapping", VENDOR_FILE),
            ("Stock on Hand", DATA_FILE),
            ("IN/OUT History", HISTORY_FILE),
            ("Orders", ORDERS_FILE),
            ("Sales Log", SALES_LOG_FILE),
        ]:
            if os.path.exists(path):
                rows = len(read_csv_safe(path))
                status_rows.append({"Data": label, "Status": "✅", "Rows": rows})
            else:
                status_rows.append({"Data": label, "Status": "—", "Rows": 0})
        st.dataframe(pd.DataFrame(status_rows), width="stretch",
                     hide_index=True)

        st.write("---")

        # ---- Import -----------------------------------------------------
        def import_item_database(df: pd.DataFrame, target_file: str, label: str,
                                 widget_key: str) -> None:
            """Preview an uploaded item list and apply it on confirmation."""
            lookup = {str(c).strip().lower(): c for c in df.columns}
            category_col = next(
                (lookup[a] for a in ("category", "cat", "카테고리", "분류")
                 if a in lookup), None
            )
            item_col = next(
                (lookup[a] for a in ("item", "name", "아이템", "품목", "품명")
                 if a in lookup), None
            )
            unit_col = next(
                (lookup[a] for a in ("unit", "단위", "규격") if a in lookup), None
            )

            if not category_col or not item_col:
                st.error(
                    f"[{label}] 'Category' 와 'Item' 컬럼을 찾을 수 없습니다. "
                    f"파일의 헤더: {list(df.columns)}"
                )
                return

            prepared = pd.DataFrame({
                "Category": df[category_col].astype(str).str.strip(),
                "Item": df[item_col].astype(str).str.strip(),
                "Unit": (df[unit_col].astype(str).str.strip()
                         if unit_col else ""),
            })
            prepared = prepared[
                (prepared["Category"] != "") & (prepared["Item"] != "")
                & (prepared["Category"].str.lower() != "nan")
                & (prepared["Item"].str.lower() != "nan")
            ].drop_duplicates(subset=["Category", "Item"])

            st.write(f"**{label}** 미리보기 — 총 {len(prepared)}개 품목")
            st.dataframe(prepared.head(10), width="stretch",
                         hide_index=True)

            unconvertible = prepared[
                ~prepared["Unit"].apply(lambda u: bool(units.grams_per_unit(u)))
            ]
            if len(unconvertible):
                st.caption(
                    f"ℹ️ {len(unconvertible)}개 품목의 단위는 판매 시 자동 차감이 "
                    "불가능합니다 (box·ea 등). 입출고 탭에서 수동 관리하세요."
                )

            if st.button(f"✅ {label} 데이터베이스에 적용",
                         key=f"apply_{widget_key}", type="primary"):
                # The existing database is snapshotted first: an accidental
                # upload of the wrong file used to be unrecoverable.
                snapshot_file(target_file, SNAPSHOT_DIR)
                atomic_write_csv(prepared, target_file)
                st.cache_data.clear()
                st.success(f"🎉 {label} 데이터베이스가 업데이트되었습니다.")
                st.rerun()

        def read_upload(uploaded) -> pd.DataFrame:
            """Read an uploaded .xlsx or .csv into a DataFrame."""
            if uploaded.name.lower().endswith((".xlsx", ".xls")):
                return pd.read_excel(uploaded)
            raw = uploaded.getvalue()
            for encoding in ("utf-8-sig", "cp949", "utf-8"):
                try:
                    return pd.read_csv(io.StringIO(raw.decode(encoding)))
                except (UnicodeDecodeError, ValueError):
                    continue
            raise ValueError("CSV 인코딩을 인식할 수 없습니다.")

        def read_pasted(text: str) -> pd.DataFrame:
            """Parse spreadsheet text pasted from Excel (tab or comma)."""
            for separator in ("\t", ","):
                try:
                    frame = pd.read_csv(io.StringIO(text), sep=separator)
                    if len(frame.columns) > 1:
                        return frame
                except Exception:
                    continue
            raise ValueError("붙여넣은 데이터를 표로 인식할 수 없습니다.")

        with st.expander("📥 엑셀 양식 다운로드 (Templates)"):
            item_sample = pd.DataFrame([
                {"Category": "채소", "Item": "양파", "Unit": "kg"},
                {"Category": "곡물", "Item": "밀가루", "Unit": "kg"},
            ])
            vendor_sample = pd.DataFrame([{
                "Category": "채소", "Item": "양파",
                "Vendor": "예시청과", "Phone": "010-1234-5678",
            }])

            def excel_bytes(frame: pd.DataFrame):
                """Render a frame as .xlsx, or None if openpyxl is unavailable.

                Excel export is optional. Letting an ImportError propagate here
                took down the entire Data Management tab -- including the
                backup and restore controls -- over a missing template file.
                """
                try:
                    buffer = io.BytesIO()
                    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
                        frame.to_excel(writer, index=False)
                    buffer.seek(0)
                    return buffer
                except ImportError:
                    return None

            template_col1, template_col2 = st.columns(2)
            for column, sample, label, filename, widget_key in [
                (template_col1, item_sample, "품목 양식",
                 "everest_item_template.xlsx", "tmpl_item"),
                (template_col2, vendor_sample, "거래처 양식",
                 "everest_vendor_template.xlsx", "tmpl_vendor"),
            ]:
                with column:
                    payload = excel_bytes(sample)
                    if payload is None:
                        st.download_button(
                            f"⬇ {label} (.csv)",
                            data=sample.to_csv(index=False).encode("utf-8-sig"),
                            file_name=filename.replace(".xlsx", ".csv"),
                            mime="text/csv",
                            key=f"{widget_key}_csv",
                            help="openpyxl 미설치로 CSV 양식을 제공합니다.",
                        )
                    else:
                        st.download_button(f"⬇ {label} (.xlsx)", data=payload,
                                           file_name=filename, key=widget_key)

        st.markdown("---")
        st.markdown("### 1. Inventory Items (재고관리용 목록)")
        inv_up_col, inv_paste_col = st.columns(2)
        with inv_up_col:
            uploaded = st.file_uploader("Upload Excel/CSV", type=["xlsx", "csv"],
                                        key="up_inventory")
            if uploaded:
                try:
                    import_item_database(read_upload(uploaded), INV_DB,
                                         "Inventory", "inv_upload")
                except Exception as exc:
                    st.error(f"업로드 오류: {exc}")
        with inv_paste_col:
            pasted = st.text_area("엑셀에서 복사하여 붙여넣기", key="paste_inventory",
                                  height=100)
            if pasted.strip():
                try:
                    import_item_database(read_pasted(pasted), INV_DB,
                                         "Inventory", "inv_paste")
                except Exception as exc:
                    st.error(f"붙여넣기 오류: {exc}")

        st.markdown("---")
        st.markdown("### 2. Purchase Items (구매/주문용 목록)")
        pur_up_col, pur_paste_col = st.columns(2)
        with pur_up_col:
            uploaded = st.file_uploader("Upload Excel/CSV", type=["xlsx", "csv"],
                                        key="up_purchase")
            if uploaded:
                try:
                    import_item_database(read_upload(uploaded), PUR_DB,
                                         "Purchase", "pur_upload")
                except Exception as exc:
                    st.error(f"업로드 오류: {exc}")
        with pur_paste_col:
            pasted = st.text_area("엑셀에서 복사하여 붙여넣기", key="paste_purchase",
                                  height=100)
            if pasted.strip():
                try:
                    import_item_database(read_pasted(pasted), PUR_DB,
                                         "Purchase", "pur_paste")
                except Exception as exc:
                    st.error(f"붙여넣기 오류: {exc}")

        st.markdown("---")
        st.markdown("### 3. Vendor Mapping (구매처 관리)")

        def import_vendor_database(df: pd.DataFrame, widget_key: str) -> None:
            """Preview and apply an uploaded vendor list."""
            lookup = {str(c).strip().lower(): c for c in df.columns}
            column = {
                "Category": next((lookup[a] for a in ("category", "cat", "카테고리")
                                  if a in lookup), None),
                "Item": next((lookup[a] for a in ("item", "name", "품목", "아이템")
                              if a in lookup), None),
                "Vendor": next((lookup[a] for a in ("vendor", "vender", "구매처",
                                                    "업체", "거래처") if a in lookup),
                               None),
                "Phone": next((lookup[a] for a in ("phone", "tel", "전화번호",
                                                   "연락처") if a in lookup), None),
            }
            if not column["Vendor"]:
                st.error(f"'Vendor' 컬럼을 찾을 수 없습니다. 헤더: {list(df.columns)}")
                return

            prepared = pd.DataFrame({
                name: (df[source].astype(str).str.strip() if source else "")
                for name, source in column.items()
            })
            prepared = prepared[prepared["Vendor"] != ""]

            st.write(f"거래처 미리보기 — 총 {len(prepared)}건")
            st.dataframe(prepared.head(10), width="stretch",
                         hide_index=True)

            if st.button("✅ 거래처 DB 적용", key=f"apply_{widget_key}",
                         type="primary"):
                snapshot_file(VENDOR_FILE, SNAPSHOT_DIR)
                atomic_write_csv(prepared, VENDOR_FILE)
                st.cache_data.clear()
                st.success("거래처 매핑이 업데이트되었습니다.")
                st.rerun()

        vendor_up_col, vendor_paste_col = st.columns(2)
        with vendor_up_col:
            uploaded = st.file_uploader("Upload Vendor Excel/CSV",
                                        type=["xlsx", "csv"], key="up_vendor")
            if uploaded:
                try:
                    import_vendor_database(read_upload(uploaded), "vendor_upload")
                except Exception as exc:
                    st.error(f"업로드 오류: {exc}")
        with vendor_paste_col:
            pasted = st.text_area("거래처 데이터 붙여넣기", key="paste_vendor",
                                  height=100)
            if pasted.strip():
                try:
                    import_vendor_database(read_pasted(pasted), "vendor_paste")
                except Exception as exc:
                    st.error(f"붙여넣기 오류: {exc}")

        st.markdown("---")
        with st.expander("⚠️ Factory Reset (데이터 초기화 — 주의!)"):
            st.error(
                "모든 재고·입출고·발주·판매 기록이 삭제됩니다. "
                "삭제 전에 자동으로 스냅샷이 저장되지만, 되돌리려면 서버 파일에 "
                "직접 접근해야 합니다."
            )
            # v2 wiped everything behind a single button press with no
            # confirmation and no snapshot.
            reset_confirm = st.text_input(
                "삭제하려면 DELETE ALL 을 정확히 입력하세요", key="data_reset_confirm"
            )
            if st.button("🧨 모든 데이터 삭제", key="data_reset", type="primary",
                         disabled=reset_confirm != "DELETE ALL"):
                try:
                    for path in config.get_all_file_paths():
                        snapshot_file(path, SNAPSHOT_DIR)
                        if os.path.exists(path):
                            os.remove(path)
                    st.session_state.purchase_cart = {}
                    st.session_state.freshly_confirmed = []
                    st.cache_data.clear()
                    st.success(f"모든 데이터가 삭제되었습니다. 스냅샷: {SNAPSHOT_DIR}")
                    st.rerun()
                except Exception as exc:
                    st.error(f"삭제 중 오류: {exc}")


# ===========================================================================
# TAB 8 — Help Manual
# ===========================================================================
with tab_help:
    st.header("🏔 Everest Inventory System — Help Manual")
    st.subheader("एभरेस्ट इन्भेन्टरी व्यवस्थापन प्रणाली — प्रयोगकर्ता पुस्तिका")
    st.markdown("---")

    st.markdown("### 1. Introduction (परिचय)")
    st.info(
        "**KO**: 에베레스트 레스토랑의 재고를 체계적으로 관리하기 위한 시스템입니다.  \n"
        "**NE**: एभरेस्ट रेस्टुरेन्टको स्टक व्यवस्थित रूपमा व्यवस्थापन गर्नको लागि यो एउटा प्रणाली हो।"
    )

    st.markdown("### 2. Access & Login (पहुँच र लगइन)")
    # The manager password used to be printed here in plain text, which made
    # the manager-only tabs open to anyone who could reach the app.
    st.write(
        "- **KO**: 첫 화면에서 아무 곳이나 터치하여 진입합니다. "
        "분석·보고서·데이터 관리 탭은 관리자 로그인이 필요합니다.\n"
        "- **NE**: पहिलो स्क्रिनमा जहाँसुकै थिचेर भित्र जानुहोस्। "
        "विश्लेषण, रिपोर्ट र डाटा व्यवस्थापन ट्याबहरूको लागि लगइन आवश्यक छ।\n"
        "- **비밀번호 (पासवर्ड)**: 매장 관리자에게 문의하세요. "
        "(Ask your store manager — the password is not published here.)"
    )

    st.markdown("---")
    st.markdown("### 3. Main Features (मुख्य विशेषताहरू)")

    for title, korean, nepali in [
        ("Tab 1: Register / Edit (재고 등록 및 수정)",
         "품목을 새로 등록하거나 현재 수량·최소 필요 수량을 설정합니다.",
         "नयाँ सामान दर्ता गर्न वा न्यूनतम आवश्यक मात्रा सेट गर्नुहोस्।"),
        ("Tab 2: View / Print (재고 조회 및 출력)",
         "지점별·카테고리별 재고를 확인하고 HTML·CSV 로 내려받습니다.",
         "शाखा वा श्रेणी अनुसार स्टक हेर्नुहोस् र फाइल डाउनलोड गर्नुहोस्।"),
        ("Tab 3: Purchase (구매 및 발주)",
         "구매 품목을 담아 구매처별 문자를 보내고, 도착 시 입고 확정하면 "
         "재고에 자동 반영됩니다.",
         "सामान अर्डर गर्नुहोस् र आइपुगेपछि 'Confirm Receipt' थिच्नुहोस्।"),
        ("Tab 4: IN / OUT Log (입출고 기록)",
         "입고(IN)·출고(OUT)를 기록하면 재고 수량이 자동으로 갱신됩니다.",
         "आएको (IN) वा प्रयोग भएको (OUT) सामान रेकर्ड गर्नुहोस्।"),
        ("Tabs 5–7: Management (관리 기능)",
         "사용량 분석, 월간 보고서, 엑셀 대량 업로드와 백업을 제공합니다.",
         "प्रयोग विश्लेषण, मासिक रिपोर्ट, एक्सेल अपलोड र ब्याकअप।"),
        ("Tab 9: Sales (판매 및 원가)",
         "메뉴 판매를 입력하면 레시피에 따라 재고가 차감되고 원가·마진이 기록됩니다.",
         "मेनु बिक्री हाल्नुहोस् — स्टक आफैं घट्छ र लागत रेकर्ड हुन्छ।"),
    ]:
        with st.expander(title):
            st.write(f"**KO**: {korean}  \n**NE**: {nepali}")

    st.markdown("---")
    st.markdown("### 4. Important Notes (महत्त्वपूर्ण कुराहरू)")

    st.warning(
        "**단위 설정 (Unit setting / एकाइ)**\n\n"
        "- **KO**: 판매 시 재고를 자동 차감하려면 품목 단위를 **kg · g · L · mL** "
        "중 하나로 등록해야 합니다. `box`·`ea`·`팩` 같은 개수 단위는 레시피의 "
        "그램(g) 사용량으로 환산할 수 없어 자동 차감되지 않으며, "
        "판매 화면에 '확인 필요' 목록으로 표시됩니다.\n"
        "- **NE**: स्टक आफैं घटाउन एकाइ **kg · g · L · mL** मध्ये एउटा राख्नुहोस्।"
    )

    st.warning(
        "**재고 부족 알림 (Low stock alert / कम स्टकको सूचना)**\n\n"
        "- **KO**: 최소 수량(Minimum Required)을 0보다 크게 설정한 품목만 알림 "
        "대상이 됩니다. 0 이면 '관리하지 않음' 으로 처리됩니다.\n"
        "- **NE**: न्यूनतम मात्रा ० भन्दा बढी राखेको सामानको मात्र सूचना आउँछ।"
    )

    if config.IS_PERSISTENT:
        st.success(
            "**데이터 보관 (Data persistence)**\n\n"
            "- **KO**: 데이터는 영구 디스크에 자동 저장되므로 앱을 꺼도 사라지지 않습니다.\n"
            "- **NE**: डाटा आफैं सुरक्षित हुन्छ, एप बन्द गरे पनि मेटिँदैन।"
        )
    else:
        st.error(
            "**데이터 보관 경고 (Data persistence warning)**\n\n"
            "- **KO**: 현재 임시 저장소를 사용 중입니다. 서버가 재시작되면 데이터가 "
            "사라질 수 있습니다. 관리자에게 영구 디스크 설정을 요청하세요.\n"
            "- **NE**: अहिले अस्थायी भण्डारण प्रयोग भइरहेको छ — डाटा हराउन सक्छ।"
        )

    st.markdown("---")
    if os.path.exists(MANUAL_FILE):
        with open(MANUAL_FILE, "rb") as handle:
            st.download_button(
                "⬇ Download Detailed Word Manual (विस्तृत पुस्तिका)",
                data=handle.read(),
                file_name="Everest_Manual.docx",
                mime=("application/vnd.openxmlformats-officedocument"
                      ".wordprocessingml.document"),
                key="help_manual",
            )
    else:
        # v2 looked for this file in the data directory rather than the project
        # root, so the button always produced an empty download.
        st.caption("상세 매뉴얼 파일을 찾을 수 없습니다.")


# ===========================================================================
# TAB 9 — Sales
# ===========================================================================
with tab_sales:
    st.header("🍽 Sales — 판매 입력 & 원가 분석")
    st.caption("메뉴 판매 시 재고 자동 차감 · 식재료 원가 계산 · 손익 기록")

    menus = get_available_menus()

    if not menus:
        st.error(
            "레시피 데이터를 찾을 수 없습니다. "
            f"`{os.path.basename(config.RECIPE_DB_FILE)}` 파일을 확인하세요."
        )
    else:
        with st.expander("⚠ 재고 부족 알림", expanded=False):
            alert_branch = st.selectbox("지점 선택", BRANCHES, key="sales_alert_branch")
            branch_alerts = get_low_stock_items(alert_branch)
            if branch_alerts:
                st.warning(f"**{alert_branch}** 재고 부족 {len(branch_alerts)}건")
                st.dataframe(pd.DataFrame(branch_alerts),
                             width="stretch", hide_index=True)
            else:
                st.success(f"**{alert_branch}** 지점 재고 부족 없음 ✅")

        st.markdown("---")
        entry_col, cost_col = st.columns([1, 1], gap="large")

        with entry_col:
            st.subheader("📋 판매 입력")
            sales_branch = st.selectbox("지점", BRANCHES, key="sales_branch")
            sales_menu = st.selectbox(
                "메뉴 선택", menus, key="sales_menu",
                help=f"레시피북에 등록된 {len(menus)}개 메뉴",
            )
            sales_servings = st.number_input("인분 수", min_value=1, max_value=999,
                                             value=1, step=1, key="sales_servings")
            sales_price = st.number_input(
                "판매가 (원, 선택)", min_value=0, value=0, step=500,
                key="sales_price", help="입력 시 마진율이 자동 계산됩니다.",
            )

            st.markdown("")
            preview_clicked = st.button("🔍 원가 미리보기", width="stretch",
                                        key="sales_preview")
            confirm_clicked = st.button("✅ 판매 확정 (재고 차감)",
                                        width="stretch", type="primary",
                                        key="sales_confirm")

        with cost_col:
            st.subheader("💰 원가 내역")

            if preview_clicked or confirm_clicked:
                breakdown, total_cost = get_menu_cost_breakdown(sales_menu,
                                                                sales_servings)
                if breakdown is None:
                    st.error(total_cost)
                else:
                    metric1, metric2, metric3 = st.columns(3)
                    metric1.metric("식재료 원가", f"₩{total_cost:,.0f}")
                    if sales_price > 0:
                        margin = sales_price - total_cost
                        margin_rate = round(margin / sales_price * 100, 1)
                        metric2.metric("마진", f"₩{margin:,.0f}")
                        metric3.metric(
                            "마진율", f"{margin_rate}%",
                            delta="양호" if margin_rate >= 60 else "점검 필요",
                            delta_color="normal" if margin_rate >= 60 else "inverse",
                        )
                    else:
                        metric2.metric("판매가", "미입력")
                        metric3.metric("마진율", "-")

                    type_labels = {"ingredient": "식재료", "prep": "프렙", "zero": "0원"}
                    st.dataframe(
                        pd.DataFrame([{
                            "재료명": line["ingredient"],
                            "원가DB 연결": line["mapped"] if line["mapped"] != "-" else "",
                            "사용량(g)": f"{line['qty_g']:.0f}g",
                            "단가(원/g)": (f"{line['price_per_g']:.2f}"
                                        if line["price_per_g"] else "-"),
                            "원가(원)": (f"₩{line['cost']:,.0f}"
                                      if line["cost"] else "-"),
                            "구분": type_labels.get(line["type"], line["type"]),
                        } for line in breakdown]),
                        width="stretch", hide_index=True,
                    )

                    if confirm_clicked:
                        ok, message, alerts = deduct_by_menu(
                            sales_menu, sales_servings, sales_branch,
                            sale_price=float(sales_price),
                        )
                        if ok:
                            st.success(f"✅ {message}")
                            if alerts:
                                st.warning(
                                    "⚠ 확인이 필요한 품목:\n"
                                    + "\n".join(f"• {a}" for a in alerts)
                                )
                            refresh_data()
                        else:
                            st.error(f"❌ 처리 실패: {message}")

        st.markdown("---")
        st.subheader("📊 판매 로그 & 손익 요약")

        log_col1, log_col2, log_col3 = st.columns(3)
        with log_col1:
            # This key was `log_branch` in v2, colliding with the IN/OUT tab.
            log_branch_filter = st.selectbox("지점 필터", ["전체"] + BRANCHES,
                                             key="sales_log_branch")
        with log_col2:
            log_start = st.date_input("시작일", value=None, key="sales_log_start")
        with log_col3:
            log_end = st.date_input("종료일", value=None, key="sales_log_end")

        sales_log = get_sales_summary(
            branch=None if log_branch_filter == "전체" else log_branch_filter,
            start_date=str(log_start) if log_start else None,
            end_date=str(log_end) if log_end else None,
        )

        if sales_log.empty:
            st.info("아직 판매 기록이 없습니다. 위에서 판매를 확정하면 여기에 기록됩니다.")
        else:
            summary1, summary2, summary3, summary4 = st.columns(4)
            summary1.metric("총 판매 건수", f"{len(sales_log)}건")
            summary2.metric("총 매출", f"₩{sales_log['SalePrice'].sum():,.0f}")
            summary3.metric("총 식재료 원가", f"₩{sales_log['FoodCost'].sum():,.0f}")

            # Average only over rows that actually have a sale price. Including
            # the zero-price rows (every POS-sourced sale) dragged the reported
            # margin toward zero and made the figure meaningless.
            priced = sales_log[sales_log["SalePrice"] > 0]
            if priced.empty:
                summary4.metric("평균 마진율", "-", help="판매가가 입력된 기록이 없습니다.")
            else:
                summary4.metric(
                    "평균 마진율", f"{priced['MarginRate'].mean():.1f}%",
                    help=f"판매가가 입력된 {len(priced)}건 기준",
                )

            st.dataframe(
                sales_log.sort_values("Date", ascending=False),
                width="stretch", hide_index=True,
            )
            st.download_button(
                "⬇ 판매 로그 다운로드 (CSV)",
                data=sales_log.to_csv(index=False).encode("utf-8-sig"),
                file_name=f"sales_log_{date.today()}.csv",
                mime="text/csv",
                key="sales_download",
            )
