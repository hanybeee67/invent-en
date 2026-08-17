"""
Unit conversion between recipe quantities and inventory quantities.
==================================================================

Why this module exists
----------------------
``recipe_db.csv`` stores every ingredient in **grams** (``qty_per_serving_g``).
``inventory_data.csv`` stores stock in whatever unit the shop counts that item
in -- kg for flour, L for oil, box for tomatoes, ea/pcs for eggs.

The previous deduction code subtracted the recipe number straight from the
stock number. Selling one curry that uses 100 g of a flour tracked in kg
removed *100 kg* of flour from stock. Stock figures drifted from reality with
every sale and nobody could see why.

This module converts a gram amount into the item's own unit, and -- just as
importantly -- reports honestly when it cannot. A "box" of tomatoes has no
fixed gram weight, so guessing would be worse than declining: those items are
returned as unconvertible so the caller can surface them to a human instead of
corrupting the count.
"""

from __future__ import annotations

from typing import Optional

# ---------------------------------------------------------------------------
# Unit vocabulary
# ---------------------------------------------------------------------------
# How many grams are in one of each mass unit.
_MASS_UNITS_IN_GRAMS: dict[str, float] = {
    "mg": 0.001,
    "밀리그램": 0.001,
    "g": 1.0,
    "gr": 1.0,
    "gram": 1.0,
    "grams": 1.0,
    "그램": 1.0,
    "kg": 1000.0,
    "kgs": 1000.0,
    "kilo": 1000.0,
    "kilogram": 1000.0,
    "킬로": 1000.0,
    "킬로그램": 1000.0,
    "근": 600.0,  # Korean market unit, 1 근 = 600 g
    "ton": 1_000_000.0,
    "t": 1_000_000.0,
}

# Volume units, converted on the standard kitchen assumption that 1 mL of a
# liquid ingredient weighs about 1 g. Accurate enough for oil/water/milk stock
# tracking, and far better than the previous behaviour of ignoring units.
_VOLUME_UNITS_IN_GRAMS: dict[str, float] = {
    "ml": 1.0,
    "mls": 1.0,
    "밀리리터": 1.0,
    "cc": 1.0,
    "l": 1000.0,
    "lt": 1000.0,
    "ltr": 1000.0,
    "liter": 1000.0,
    "litre": 1000.0,
    "liters": 1000.0,
    "리터": 1000.0,
}

# Units that count discrete objects. There is no universal gram weight for
# these, so a gram-based recipe line cannot be converted without a per-item
# pack weight. Listed explicitly so we can give a precise error message.
_COUNT_UNITS: frozenset[str] = frozenset(
    {
        "ea", "each", "pc", "pcs", "piece", "pieces",
        "개", "낱개", "구",
        "box", "boxes", "박스",
        "pack", "packs", "팩",
        "bag", "bags", "봉", "봉지",
        "btl", "bottle", "bottles", "병",
        "can", "cans", "캔",
        "포", "포대", "자루", "단", "속", "판", "통", "말", "묶음", "세트", "set",
    }
)


def normalize_unit(unit: Optional[str]) -> str:
    """Reduce a raw unit string to a lookup key.

    Handles the real-world mess in the item database: trailing spaces, mixed
    case, and parenthetical notes like ``"kg (20kg 1박스)"``.
    """
    if unit is None:
        return ""
    text = str(unit).strip().lower()
    if text in ("nan", "none", "-"):
        return ""
    # Drop any parenthetical annotation: "kg (박스)" -> "kg"
    if "(" in text:
        text = text.split("(", 1)[0].strip()
    return text.replace(".", "").strip()


def is_mass_unit(unit: Optional[str]) -> bool:
    """True if the unit measures weight (g, kg, 근, ...)."""
    return normalize_unit(unit) in _MASS_UNITS_IN_GRAMS


def is_volume_unit(unit: Optional[str]) -> bool:
    """True if the unit measures volume (mL, L, ...)."""
    return normalize_unit(unit) in _VOLUME_UNITS_IN_GRAMS


def is_count_unit(unit: Optional[str]) -> bool:
    """True if the unit counts discrete objects (ea, box, pack, ...)."""
    return normalize_unit(unit) in _COUNT_UNITS


def grams_per_unit(unit: Optional[str]) -> Optional[float]:
    """Grams contained in one ``unit``, or None if that is not knowable.

    Returns None for count units (box, ea, pack) and unrecognised units.
    """
    key = normalize_unit(unit)
    if not key:
        return None
    if key in _MASS_UNITS_IN_GRAMS:
        return _MASS_UNITS_IN_GRAMS[key]
    if key in _VOLUME_UNITS_IN_GRAMS:
        return _VOLUME_UNITS_IN_GRAMS[key]
    return None


def convert_grams(grams: float, target_unit: Optional[str]) -> Optional[float]:
    """Convert ``grams`` into ``target_unit``.

    Returns the converted amount, or None when the target unit is a count unit
    or is not recognised -- the caller must then skip the deduction and report
    the item rather than subtract a meaningless number.

    >>> convert_grams(1500, "kg")
    1.5
    >>> convert_grams(250, "g")
    250.0
    >>> convert_grams(100, "box") is None
    True
    """
    factor = grams_per_unit(target_unit)
    if factor is None or factor <= 0:
        return None
    return float(grams) / factor


def describe_unit_problem(unit: Optional[str]) -> str:
    """Explain, in Korean, why a unit could not be converted.

    Used to build the operator-facing warning list so a manager knows exactly
    what to adjust by hand.
    """
    key = normalize_unit(unit)
    if not key:
        return "단위가 비어 있어 자동 차감할 수 없습니다. 품목 단위를 등록해 주세요."
    if key in _COUNT_UNITS:
        return (
            f"'{unit}'은(는) 개수 단위라 그램(g) 레시피에서 자동 환산할 수 없습니다. "
            "수동으로 차감해 주세요."
        )
    return (
        f"알 수 없는 단위 '{unit}'. kg·g·L·mL 중 하나로 등록하면 자동 차감됩니다."
    )


def supported_units() -> list[str]:
    """All units that support automatic deduction, for UI dropdowns/help."""
    return sorted(set(_MASS_UNITS_IN_GRAMS) | set(_VOLUME_UNITS_IN_GRAMS))
