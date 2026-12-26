"""Mock ERP service: purchase orders, warehouse stock and backup vendors from backend/data/erp/*.json.

Fault injection (for testing retries): POST /admin/faults {"fail_next": 2, "mode": "503"}
makes the next 2 data requests fail with HTTP 503 ("timeout" mode sleeps longer than the client waits).
You can also set MOCK_ERP_FAIL_RATE=0.2 to fail 20% of requests at random.

    uvicorn mock_erp.main:app --port 8100
"""
from __future__ import annotations

import asyncio
import json
import os
import random
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

DATA = Path(os.getenv("DATA_DIR", Path(__file__).resolve().parent.parent / "data")) / "erp"
FAIL_RATE = float(os.getenv("MOCK_ERP_FAIL_RATE", "0"))
TIMEOUT_SLEEP_S = float(os.getenv("MOCK_ERP_TIMEOUT_SLEEP_S", "5"))

app = FastAPI(title="Mock ERP (synthetic)", version="1.0")
_faults = {"fail_next": 0, "mode": "503"}
_rng = random.Random(7)


def _load(name: str, key: str) -> list[dict]:
    return json.loads((DATA / name).read_text())[key]


class Faults(BaseModel):
    fail_next: int = 0
    mode: str = "503"          # "503" or "timeout"


@app.middleware("http")
async def inject_faults(request: Request, call_next):
    path = request.url.path
    if path.startswith("/admin") or path == "/health":
        return await call_next(request)
    fail = False
    if _faults["fail_next"] > 0:
        _faults["fail_next"] -= 1
        fail = True
    elif FAIL_RATE and _rng.random() < FAIL_RATE:
        fail = True
    if fail:
        if _faults["mode"] == "timeout":
            await asyncio.sleep(TIMEOUT_SLEEP_S)
        return JSONResponse({"detail": "ERP temporarily unavailable (injected fault)"}, status_code=503)
    return await call_next(request)


@app.get("/health")
async def health():
    return {"status": "ok", "synthetic": True}


@app.post("/admin/faults")
async def set_faults(f: Faults):
    _faults.update(f.model_dump())
    return _faults


@app.get("/purchase-orders")
async def purchase_orders(status: Optional[str] = "OPEN"):
    rows = _load("purchase_orders.json", "purchase_orders")
    return {"purchase_orders": [r for r in rows if not status or r["status"] == status]}


@app.get("/purchase-orders/{po_id}")
async def purchase_order(po_id: str):
    for r in _load("purchase_orders.json", "purchase_orders"):
        if r["po_id"] == po_id:
            return r
    raise HTTPException(404, f"PO {po_id} not found")


@app.get("/inventory")
async def inventory(warehouse_id: Optional[str] = None, sku: Optional[str] = None):
    rows = _load("inventory.json", "inventory")
    rows = [r for r in rows if (not warehouse_id or r["warehouse_id"] == warehouse_id) and (not sku or r["sku"] == sku)]
    return {"inventory": rows}


@app.get("/vendors")
async def vendors(sku: Optional[str] = None):
    rows = _load("vendors.json", "vendors")
    return {"vendors": [r for r in rows if not sku or r["sku"] == sku]}
