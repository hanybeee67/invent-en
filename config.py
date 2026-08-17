"""
Configuration for the Everest Inventory System.

This module is the **single source of truth** for where data lives. Nothing
else in the codebase may compute a data path on its own.

Why that rule matters: before v3, ``config.py`` resolved storage to the Render
persistent disk (``/data``) while ``core/logic.py`` hardcoded the in-repo
``data/`` folder. The Streamlit UI and the POS API were therefore reading and
writing two different inventory files. Sales deducted through the POS never
appeared in the app, and everything the Sales tab wrote lived on the container
filesystem, which Render wipes on every restart and deploy.
"""

import os

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    # python-dotenv is a convenience for local development only. In production
    # the platform injects real environment variables, so a missing package
    # must not take the whole app down.
    pass

# ==================== Application Settings ====================
APP_NAME = "Everest Inventory Management System"
APP_VERSION = "3.0.0"
APP_ENVIRONMENT = os.getenv("ENVIRONMENT", "production")
DEBUG = os.getenv("DEBUG", "false").lower() == "true"
IS_PRODUCTION = APP_ENVIRONMENT.lower() == "production"

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))

# ==================== Branch Configuration ====================
# Order matters: it is the fallback ordering used for display. Branch identity
# for the POS API is resolved by explicit id mapping, never by position.
BRANCHES = [
    "동대문",
    "굿모닝시티",
    "양재",
    "수원영통",
    "동탄",
    "영등포",
    "룸비니",
]

# POS ``branches.id`` -> branch name. Overridable without a code change via the
# BRANCH_ID_MAP env var, formatted as "1:동탄,2:동대문,...".
_DEFAULT_BRANCH_ID_MAP = {
    1: "동탄",
    2: "동대문",
    3: "굿모닝시티",
    4: "양재",
    5: "수원영통",
    6: "영등포",
    7: "룸비니",
}


def _parse_branch_id_map(raw: str | None) -> dict[int, str]:
    """Parse the BRANCH_ID_MAP env var, falling back to the default map."""
    if not raw:
        return dict(_DEFAULT_BRANCH_ID_MAP)
    parsed: dict[int, str] = {}
    for pair in raw.split(","):
        if ":" not in pair:
            continue
        key, _, name = pair.partition(":")
        try:
            parsed[int(key.strip())] = name.strip()
        except ValueError:
            continue
    return parsed or dict(_DEFAULT_BRANCH_ID_MAP)


BRANCH_ID_MAP = _parse_branch_id_map(os.getenv("BRANCH_ID_MAP"))

# ==================== Storage Configuration ====================
# Resolution order:
#   1. DATA_DIR env var  -- explicit override, used by tests and self-hosting
#   2. /data             -- Render persistent disk, when mounted
#   3. <project>/data    -- local development
_ENV_DATA_DIR = os.getenv("DATA_DIR", "").strip()

if _ENV_DATA_DIR:
    BASE_DIR = os.path.abspath(_ENV_DATA_DIR)
    STORAGE_MODE = "Persistent 🟢"
    STORAGE_MESSAGE = f"Data is saved to the configured directory ({BASE_DIR})."
    IS_PERSISTENT = True
elif os.path.isdir("/data"):
    BASE_DIR = "/data"
    STORAGE_MODE = "Persistent 🟢"
    STORAGE_MESSAGE = "Data is saved to the Render Persistent Disk (/data)."
    IS_PERSISTENT = True
else:
    BASE_DIR = os.path.join(PROJECT_ROOT, "data")
    STORAGE_MODE = "Temporary ⚠️"
    STORAGE_MESSAGE = (
        "Data is saved to the local project folder. On a cloud host this is "
        "wiped on every restart -- mount a persistent disk before going live."
    )
    IS_PERSISTENT = False

os.makedirs(BASE_DIR, exist_ok=True)

# Snapshots taken automatically before destructive operations.
SNAPSHOT_DIR = os.path.join(BASE_DIR, "snapshots")

# ==================== File Paths ====================
# Transactional data (changes constantly)
DATA_FILE = os.path.join(BASE_DIR, "inventory_data.csv")      # Stock on hand
HISTORY_FILE = os.path.join(BASE_DIR, "stock_history.csv")    # IN/OUT log
ORDERS_FILE = os.path.join(BASE_DIR, "orders_db.csv")         # Purchase orders
SALES_LOG_FILE = os.path.join(BASE_DIR, "sales_log.csv")      # Sales + margin

# Master data (edited occasionally by a manager)
INV_DB = os.path.join(BASE_DIR, "inventory_db.csv")           # Stock item list
PUR_DB = os.path.join(BASE_DIR, "purchase_db.csv")            # Orderable items
VENDOR_FILE = os.path.join(BASE_DIR, "vendor_mapping.csv")    # Vendor contacts

# Recipe / costing reference data. These ship with the repo, so if the
# persistent disk does not have a copy yet we fall back to the bundled one
# rather than showing the user an empty menu list.
_REPO_DATA_DIR = os.path.join(PROJECT_ROOT, "data")


def _reference_path(filename: str) -> str:
    """Prefer the persistent-disk copy; fall back to the bundled repo copy."""
    disk_path = os.path.join(BASE_DIR, filename)
    if os.path.exists(disk_path):
        return disk_path
    repo_path = os.path.join(_REPO_DATA_DIR, filename)
    return repo_path if os.path.exists(repo_path) else disk_path


RECIPE_DB_FILE = _reference_path("recipe_db.csv")
INGREDIENT_MAP_FILE = _reference_path("ingredient_mapping_final.csv")
PRICE_DB_FILE = _reference_path("ingredient_price_db.csv")
PREP_PRICE_FILE = _reference_path("prep_price_db.csv")

# Documentation bundled with the app (lives in the repo, not the data disk).
MANUAL_FILE = os.path.join(PROJECT_ROOT, "Everest_Manual.docx")

# Legacy
ITEM_FILE = os.path.join(BASE_DIR, "food ingredients.txt")

# ==================== Security Settings ====================
SESSION_TIMEOUT = int(os.getenv("SESSION_TIMEOUT", "1800"))   # 30 minutes
MANAGER_PASSWORD = os.getenv("MANAGER_PASSWORD") or None
MANAGER_PASSWORD_HASH = os.getenv("MANAGER_PASSWORD_HASH") or None
PASSWORD_SALT = os.getenv("PASSWORD_SALT", "everest_inventory_salt_2026")

# Failed-login lockout
MAX_LOGIN_ATTEMPTS = int(os.getenv("MAX_LOGIN_ATTEMPTS", "5"))
LOCKOUT_SECONDS = int(os.getenv("LOCKOUT_SECONDS", "300"))

# A password must be configured before the app can be considered production
# ready. When it is not, the app runs in an explicitly-flagged insecure mode.
HAS_CONFIGURED_PASSWORD = bool(MANAGER_PASSWORD or MANAGER_PASSWORD_HASH)

# ==================== POS API Settings ====================
INTERNAL_API_KEY = os.getenv("INTERNAL_API_KEY", "").strip()
# Comma-separated list of allowed browser origins. "*" is only honoured
# outside production.
API_ALLOWED_ORIGINS = [
    o.strip() for o in os.getenv("API_ALLOWED_ORIGINS", "").split(",") if o.strip()
]

# ==================== Inventory Behaviour ====================
# Whether stock is allowed to go below zero. Off by default: a negative count
# is always a data-entry error, and silently storing it hides the mistake.
ALLOW_NEGATIVE_STOCK = os.getenv("ALLOW_NEGATIVE_STOCK", "false").lower() == "true"

# ==================== Backup Settings ====================
ENABLE_AUTO_BACKUP = os.getenv("ENABLE_AUTO_BACKUP", "true").lower() == "true"
BACKUP_RETENTION_DAYS = int(os.getenv("BACKUP_RETENTION_DAYS", "30"))

# ==================== Google Drive Settings ====================
GOOGLE_KEY_JSON = os.getenv("GOOGLE_KEY_JSON", None)
DRIVE_FOLDER_ID = os.getenv("DRIVE_FOLDER_ID", "").strip()

# ==================== UI Settings ====================
TAB_NAMES = [
    "✏ Register / Edit",
    "📊 View / Print",
    "🛒 Purchase",
    "📦 IN / OUT Log",
    "📈 Usage Analysis",
    "📄 Monthly Report",
    "💾 Data Management",
    "❓ Help Manual",
    "🍽 Sales",
]
# Kept as aliases so any external script importing the old names still works.
TAB_NAMES_DESKTOP = TAB_NAMES
TAB_NAMES_MOBILE = ["✏️", "📊", "🛒", "📦", "📈", "📄", "💾", "❓", "🍽"]

# ==================== Data Schema ====================
INVENTORY_COLUMNS = [
    "Branch", "Item", "Category", "Unit", "CurrentQty", "MinQty", "Note", "Date",
]
HISTORY_COLUMNS = ["Date", "Branch", "Category", "Item", "Unit", "Type", "Qty"]
ORDERS_COLUMNS = [
    "OrderId", "Date", "Branch", "Vendor", "Items", "Status", "CreatedDate",
]
ITEM_DB_COLUMNS = ["Category", "Item", "Unit"]
VENDOR_COLUMNS = ["Category", "Item", "Vendor", "Phone"]
SALES_LOG_COLUMNS = [
    "Date", "Branch", "Menu", "Servings", "SalePrice", "FoodCost",
    "Margin", "MarginRate", "RefId",
]

# Numeric columns per table, used to coerce CSV strings back to numbers.
INVENTORY_NUMERIC = ["CurrentQty", "MinQty"]
HISTORY_NUMERIC = ["Qty"]
SALES_NUMERIC = ["Servings", "SalePrice", "FoodCost", "Margin", "MarginRate"]


# ==================== Helpers ====================
def get_all_file_paths() -> list[str]:
    """Every file that must be included in a backup."""
    return [
        DATA_FILE,
        HISTORY_FILE,
        ORDERS_FILE,
        SALES_LOG_FILE,
        INV_DB,
        PUR_DB,
        VENDOR_FILE,
    ]


def get_startup_warnings() -> list[str]:
    """Misconfigurations worth showing an operator on every page load.

    These are conditions that will silently lose data or leave the system open,
    so they are surfaced in the UI rather than buried in logs.
    """
    warnings: list[str] = []

    if not IS_PERSISTENT:
        warnings.append(
            "저장소가 임시(Temporary) 상태입니다. 클라우드에서는 재시작 시 "
            "데이터가 사라집니다. Render 영구 디스크를 /data 에 연결하세요."
        )
    if not HAS_CONFIGURED_PASSWORD:
        warnings.append(
            "관리자 비밀번호가 설정되지 않아 기본값으로 동작 중입니다. "
            "환경변수 MANAGER_PASSWORD 를 반드시 설정하세요."
        )
    if IS_PRODUCTION and not INTERNAL_API_KEY:
        warnings.append(
            "INTERNAL_API_KEY 가 비어 있습니다. POS 연동 API 가 인증 없이 "
            "열려 있으면 누구나 재고를 변경할 수 있습니다."
        )
    return warnings


def get_config_summary() -> dict:
    """Configuration snapshot for the health endpoint and debugging."""
    return {
        "app_name": APP_NAME,
        "version": APP_VERSION,
        "environment": APP_ENVIRONMENT,
        "storage": {
            "base_dir": BASE_DIR,
            "mode": STORAGE_MODE,
            "persistent": IS_PERSISTENT,
        },
        "security": {
            "password_configured": HAS_CONFIGURED_PASSWORD,
            "api_key_configured": bool(INTERNAL_API_KEY),
        },
        "branches": len(BRANCHES),
        "warnings": get_startup_warnings(),
    }


if __name__ == "__main__":
    import json

    print(json.dumps(get_config_summary(), indent=2, ensure_ascii=False))
    print("\nData files:")
    for path in get_all_file_paths():
        marker = "✅" if os.path.exists(path) else "—"
        print(f"  {marker} {os.path.basename(path)}")
