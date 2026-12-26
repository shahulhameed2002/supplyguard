"""Health, contracts viewer, demo scenarios and the evaluation endpoint."""
from __future__ import annotations

import base64
import json

from fastapi import APIRouter, HTTPException, Request

from app.config import settings

router = APIRouter(tags=["system"])


@router.get("/health", summary="Application, database, contract index and ERP readiness")
async def health(request: Request):
    svc = request.app.state.services
    db_ok = await svc.store.ping()
    erp_ok = await svc.erp.health()
    lib = svc.library
    status = "ok" if db_ok and lib.ready else "degraded"
    return {"status": status, "database": "ok" if db_ok else "down",
            "contract_index": {"ready": lib.ready, "contracts": len(lib.contracts),
                               "sections": sum(len(c.sections) for c in lib.contracts.values())},
            "erp": "ok" if erp_ok else "unreachable",
            "llm_provider": svc.llm.name if svc.llm.enabled else "rules"}


@router.get("/api/v1/contracts", summary="Contracts in the library with their sections")
async def contracts(request: Request):
    lib = request.app.state.services.library
    return [{"contract_id": c.contract_id, "doc_name": c.doc_name, "parties": c.parties,
             "sections": [{"number": s.number, "title": s.title, "text": s.text, "page": s.page}
                          for s in c.sections]} for c in lib.contracts.values()]


@router.get("/api/v1/demo/scenarios", summary="Sample scenarios (synthetic) for the demo")
async def scenarios():
    out = []
    for p in sorted(settings.scenarios_dir.glob("S*.json")):
        s = json.loads(p.read_text())
        out.append({"id": s["id"], "title": s["title"], "notices": s["notices"],
                    "expected_status": s["expected"]["status"]})
    return out


@router.get("/api/v1/demo/scenarios/{sid}", summary="A ready-to-send ingest body for one sample scenario")
async def scenario(sid: str):
    p = settings.scenarios_dir / f"{sid}.json"
    if not p.exists():
        raise HTTPException(404, "scenario not found")
    s = json.loads(p.read_text())
    notices = []
    for name in s["notices"]:
        f = settings.scenarios_dir / "notices" / name
        if name.lower().endswith(".pdf"):
            notices.append({"filename": name, "pdf_base64": base64.b64encode(f.read_bytes()).decode(),
                            "preview": _pdf_preview(f)})
        else:
            notices.append({"filename": name, "text": f.read_text()})
    return {"id": s["id"], "title": s["title"], "notices": notices, "orders": s["orders"],
            "expected": s["expected"]}


def _pdf_preview(path) -> str:
    from app.services.ingest import pdf_to_text
    return pdf_to_text(path.read_bytes())


@router.get("/api/v1/evals/latest", summary="Last saved evaluation results")
async def eval_latest():
    p = settings.data_dir.parent / "evals" / "results.json"
    if not p.exists():
        return {"available": False}
    return {"available": True, **json.loads(p.read_text())}


@router.post("/api/v1/evals/run", summary="Run the 8-scenario evaluation (isolated test database) and save results")
async def eval_run():
    from evals.runner import run_isolated
    return await run_isolated(repeats=3, save=True)
