"""
Everest Inventory API
=====================

REST API used by the POS to deduct stock when an order is paid.

Security posture (changed in v3)
--------------------------------
The v2 server only enforced the API key *if* ``INTERNAL_API_KEY`` happened to
be set, and allowed every browser origin. A deployment that forgot the
environment variable exposed unauthenticated, internet-reachable endpoints
that mutate live inventory. It now **fails closed**: in production a missing
key makes every authenticated endpoint return 503 rather than run unprotected,
and CORS origins must be listed explicitly.

Run locally:
    uvicorn api_server:app --host 127.0.0.1 --port 8000 --reload
"""

from __future__ import annotations

import logging
import os
import sys
from typing import List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

import config
from core.logic import (
    deduct_by_menu,
    get_available_menus,
    get_low_stock_items,
    get_menu_cost_breakdown,
)

logging.basicConfig(
    level=logging.DEBUG if config.DEBUG else logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("everest.api")

app = FastAPI(
    title="Everest Inventory API",
    description="Everest POS ↔ inventory integration",
    version=config.APP_VERSION,
    # The interactive docs describe how to mutate inventory, so they are only
    # exposed outside production.
    docs_url=None if config.IS_PRODUCTION else "/docs",
    redoc_url=None,
)

# Only the origins an operator explicitly listed. A wildcard is permitted
# outside production so local POS development stays convenient.
_allowed_origins = config.API_ALLOWED_ORIGINS or (
    [] if config.IS_PRODUCTION else ["*"]
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["X-API-Key", "Content-Type"],
)

if config.IS_PRODUCTION and not config.INTERNAL_API_KEY:
    logger.error(
        "INTERNAL_API_KEY is not set. Authenticated endpoints will return 503 "
        "until it is configured -- refusing to serve inventory writes without "
        "authentication."
    )


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
def verify_api_key(x_api_key: Optional[str]) -> None:
    """Reject a request without a valid API key.

    Uses a constant-time comparison so the key cannot be recovered by timing
    repeated requests.
    """
    import hmac

    if not config.INTERNAL_API_KEY:
        if config.IS_PRODUCTION:
            raise HTTPException(
                status_code=503,
                detail=(
                    "서버에 INTERNAL_API_KEY 가 설정되지 않았습니다. "
                    "인증 없이 재고를 변경할 수 없습니다."
                ),
            )
        return  # development convenience only

    if not x_api_key or not hmac.compare_digest(
        str(x_api_key), config.INTERNAL_API_KEY
    ):
        raise HTTPException(status_code=401, detail="인증 실패: 유효하지 않은 API Key")


def resolve_branch(branch_id: int) -> str:
    """Map a POS branch id to a branch name.

    An unknown id is an error, not something to paper over. v2 silently fell
    back to the first configured branch, so a POS misconfiguration quietly
    deducted stock from the wrong shop.
    """
    name = config.BRANCH_ID_MAP.get(branch_id)
    if not name:
        raise HTTPException(
            status_code=400,
            detail=(
                f"알 수 없는 branch_id={branch_id}. "
                f"사용 가능: {sorted(config.BRANCH_ID_MAP)}"
            ),
        )
    if name not in config.BRANCHES:
        raise HTTPException(
            status_code=500,
            detail=f"branch_id={branch_id} 가 등록되지 않은 지점 '{name}' 을 가리킵니다.",
        )
    return name


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class DeductItem(BaseModel):
    item_id: str = Field(..., min_length=1, description="POS menu name (name_ko)")
    qty: int = Field(..., gt=0, le=999, description="Servings sold")
    note: Optional[str] = "POS 판매 자동차감"


class DeductRequest(BaseModel):
    branch_id: int = Field(..., description="POS branches.id")
    items: List[DeductItem] = Field(..., min_length=1)
    source: Optional[str] = "pos"
    order_id: Optional[str] = Field(
        None,
        description=(
            "POS order id. Strongly recommended: it makes the call idempotent, "
            "so a retry after a network timeout does not deduct stock twice."
        ),
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@app.get("/api/health", tags=["system"])
def health_check():
    """Liveness and configuration check. No authentication required."""
    return {
        "status": "ok",
        "service": "Everest Inventory API",
        "version": config.APP_VERSION,
        "storage_mode": config.STORAGE_MODE,
        "persistent": config.IS_PERSISTENT,
        "auth_configured": bool(config.INTERNAL_API_KEY),
        "warnings": config.get_startup_warnings(),
    }


@app.get("/api/recipe/ingredients", tags=["recipe"])
def get_recipe_ingredients(
    menuId: str = Query(..., min_length=1, description="POS menu name (name_ko)"),
    servings: int = Query(1, gt=0, le=999),
    x_api_key: Optional[str] = Header(None),
):
    """Ingredients and food cost for a menu item."""
    verify_api_key(x_api_key)

    items, result = get_menu_cost_breakdown(menuId, servings=servings)
    if items is None:
        raise HTTPException(status_code=404, detail=str(result))

    return {
        "menu_id": menuId,
        "menu_name": menuId,
        "servings": servings,
        "items": [
            {
                "item_id": i["mapped"],
                "name": i["ingredient"],
                "qty": i["qty_g"],
                "unit": "g",
            }
            for i in items
            if i.get("type") not in ("skip", "zero")
        ],
        "total_cost": result,
    }


@app.post("/api/inventory/out", tags=["inventory"])
def deduct_inventory(
    request: DeductRequest,
    x_api_key: Optional[str] = Header(None),
):
    """Deduct stock for menus sold. Called by the POS after payment.

    Pass ``order_id`` so retries are idempotent. Each menu line is deducted
    independently; a failure on one line does not roll back the others, and
    every failure is reported in ``errors``.
    """
    verify_api_key(x_api_key)
    branch_name = resolve_branch(request.branch_id)

    alerts: List[str] = []
    errors: List[str] = []
    deducted = 0

    for index, item in enumerate(request.items):
        # Derive a per-line reference so one order containing the same menu
        # twice still records both lines, while a retry of the whole order
        # matches the original references and is ignored.
        ref_id = f"{request.order_id}:{index}" if request.order_id else None
        try:
            ok, message, item_alerts = deduct_by_menu(
                menu_name=item.item_id,
                servings=item.qty,
                branch=branch_name,
                sale_price=0,  # sale prices are owned by the POS database
                ref_id=ref_id,
            )
            if ok:
                deducted += 1
                alerts.extend(item_alerts)
            else:
                errors.append(f"{item.item_id}: {message}")
        except Exception as exc:  # never let one bad line 500 the whole call
            logger.exception("Deduction failed for %s", item.item_id)
            errors.append(f"{item.item_id}: {exc}")

    logger.info(
        "POS deduction branch=%s order=%s ok=%d errors=%d",
        branch_name, request.order_id, deducted, len(errors),
    )

    return {
        "success": not errors,
        "branch": branch_name,
        "deducted": deducted,
        "alerts": alerts,
        "errors": errors,
        "message": (
            f"재고 차감 완료 | 지점: {branch_name} | {deducted}개 메뉴 처리"
            if not errors
            else f"일부 오류: {'; '.join(errors)}"
        ),
    }


@app.get("/api/inventory/alerts", tags=["inventory"])
def get_inventory_alerts(
    branch_id: int = Query(..., description="POS branch id"),
    x_api_key: Optional[str] = Header(None),
):
    """Items at or below their minimum stock level for one branch."""
    verify_api_key(x_api_key)
    branch_name = resolve_branch(branch_id)
    low_items = get_low_stock_items(branch_name)
    return {
        "branch": branch_name,
        "low_stock_count": len(low_items),
        "items": low_items,
    }


@app.get("/api/menus", tags=["recipe"])
def list_menus(x_api_key: Optional[str] = Header(None)):
    """Every menu registered in the recipe book."""
    verify_api_key(x_api_key)
    menus = get_available_menus()
    return {"count": len(menus), "menus": menus}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("api_server:app", host="127.0.0.1", port=8000, reload=True)
