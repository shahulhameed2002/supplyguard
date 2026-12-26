"""/api/v1/incidents: ingest, read, list, trace and approve."""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.adapters.store import now_iso
from app.config import settings
from app.orchestration import workflow
from app.schemas import (ApproveIn, IncidentState, IncidentSummary, IngestJSON, IngestResponse, MitigationReport,
                         NoticeIn, OrdersPayload, Status)
from app.services.ingest import BadInput, document_from_bytes, document_from_notice

router = APIRouter(prefix="/api/v1/incidents", tags=["incidents"])


def _svc(request: Request) -> workflow.Services:
    return request.app.state.services


async def _read_request(request: Request) -> tuple[list, OrdersPayload, str]:
    """Accept JSON ({"notices": [...], "orders": {...}}) or multipart (files + notice_text + orders)."""
    ctype = request.headers.get("content-type", "")
    h = hashlib.sha256()
    if ctype.startswith("multipart/form-data"):
        form = await request.form()
        docs = []
        for f in form.getlist("files") + form.getlist("notice_files"):
            if hasattr(f, "read"):
                data = await f.read()
                h.update(f.filename.encode() + b"\0" + data)
                docs.append(await document_from_bytes(f.filename or "notice", data))
        for i, t in enumerate(form.getlist("notice_text")):
            if isinstance(t, str) and t.strip():
                h.update(t.encode())
                docs.append(await document_from_notice(NoticeIn(filename=f"notice_{i + 1}.txt", text=t)))
        orders_raw = form.get("orders") or "{}"
        h.update(orders_raw.encode() if isinstance(orders_raw, str) else b"")
        try:
            orders = OrdersPayload.model_validate_json(orders_raw)
        except ValidationError as e:
            raise HTTPException(422, f"orders is not valid order JSON: {e.errors()[:3]}")
        if not docs:
            raise HTTPException(422, "send at least one notice (files or notice_text)")
        return docs, orders, h.hexdigest()
    raw = await request.body()
    h.update(raw)
    try:
        body = IngestJSON.model_validate_json(raw)
    except ValidationError as e:
        raise HTTPException(422, json.loads(e.json(include_url=False))[:5])
    docs = [await document_from_notice(n) for n in body.notices]
    return docs, body.orders, h.hexdigest()


@router.post("/ingest", response_model=IngestResponse,
             summary="Ingest disruption notices (PDF/text) + order JSON and run the full workflow")
async def ingest(request: Request, idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key")):
    svc = _svc(request)
    try:
        docs, orders, body_hash = await _read_request(request)
    except BadInput as e:
        raise HTTPException(422, str(e))

    incident_id = str(uuid.uuid4())
    if idempotency_key:
        existing = await svc.store.claim_key(idempotency_key, body_hash, incident_id)
        if existing:
            if existing["body_hash"] != body_hash:
                raise HTTPException(409, "Idempotency-Key was already used with a different request body")
            row = await svc.store.get_incident(existing["incident_id"])
            if row and row["status"] == Status.PROCESSING.value:
                raise HTTPException(409, "this request is still being processed; retry shortly")
            if row and row["status"] != Status.FAILED.value and row["report_json"]:
                report = MitigationReport.model_validate_json(row["report_json"])
                return IngestResponse(incident_id=report.incident_id, status=report.status, report=report,
                                      idempotent_replay=True)
            # a failed run may be retried with the same key
            await svc.store.release_key(idempotency_key)
            await svc.store.claim_key(idempotency_key, body_hash, incident_id)

    state = IncidentState(incident_id=incident_id, created_at=now_iso(), as_of=orders.as_of or date.today(),
                          documents=docs, orders=orders.purchase_orders or [],
                          extraction_mode=svc.llm.name if svc.llm.enabled else "rules")
    title = ", ".join(d.filename for d in docs)[:200]
    await svc.store.create_incident(incident_id, title, state.model_dump_json())
    report = await workflow.run(state, svc)
    return IngestResponse(incident_id=incident_id, status=report.status, report=report)


@router.get("", response_model=list[IncidentSummary], summary="List incidents, newest first")
async def list_incidents(request: Request):
    out = []
    for r in await _svc(request).store.list_incidents():
        rep = MitigationReport.model_validate_json(r["report_json"]) if r["report_json"] else None
        title = r["title"]
        if rep and rep.disruption:
            d = rep.disruption
            title = f"{d.event_type.replace('_', ' ')}: {d.entity}, {d.delay_days} days"
        out.append(IncidentSummary(
            incident_id=r["incident_id"], status=r["status"], created_at=r["created_at"], updated_at=r["updated_at"],
            confidence_score=rep.confidence_score if rep else None,
            total_exposure=rep.financial_breakdown.total_exposure if rep and rep.financial_breakdown else None,
            affected_pos=rep.affected_pos if rep else [], title=title))
    return out


@router.get("/{incident_id}", response_model=MitigationReport,
            summary="Current status, financial breakdown, cited clauses and conflict flags")
async def get_incident(incident_id: str, request: Request):
    row = await _svc(request).store.get_incident(incident_id)
    if not row:
        raise HTTPException(404, "incident not found")
    if not row["report_json"]:
        return JSONResponse({"incident_id": incident_id, "status": row["status"]}, status_code=202)
    return MitigationReport.model_validate_json(row["report_json"])


@router.get("/{incident_id}/trace", summary="The workflow steps that ran, with checkpoint times")
async def trace(incident_id: str, request: Request):
    svc = _svc(request)
    if not await svc.store.get_incident(incident_id):
        raise HTTPException(404, "incident not found")
    row = await svc.store.get_incident(incident_id)
    state = IncidentState.model_validate_json(row["state_json"])
    return {"incident_id": incident_id, "steps": await svc.store.trace(incident_id),
            "signals": [s.model_dump(mode="json") for s in state.signals],
            "documents": [{"filename": d.filename, "kind": d.kind, "text": d.text} for d in state.documents]}


@router.post("/{incident_id}/approve", response_model=MitigationReport,
             summary="Approve a paused incident (X-API-Key) and finish it from saved state")
async def approve(incident_id: str, request: Request, body: Optional[ApproveIn] = None,
                  x_api_key: Optional[str] = Header(None, alias="X-API-Key")):
    if not x_api_key or x_api_key != settings.api_key:
        raise HTTPException(401, "missing or invalid X-API-Key")
    svc = _svc(request)
    row = await svc.store.get_incident(incident_id)
    if not row:
        raise HTTPException(404, "incident not found")
    body = body or ApproveIn()
    if row["status"] == Status.COMPLETED.value:
        report = MitigationReport.model_validate_json(row["report_json"])
        if report.hitl.approved_by:      # already approved: same answer again (idempotent)
            return report
        raise HTTPException(409, "incident completed without needing approval")
    if row["status"] != Status.PAUSED_HITL_REQUIRED.value:
        raise HTTPException(409, f"incident is {row['status']}, not paused")
    if not await svc.store.set_status_if(incident_id, Status.PAUSED_HITL_REQUIRED.value, Status.PROCESSING.value):
        raise HTTPException(409, "incident is being approved by another request")
    state = IncidentState.model_validate_json(row["state_json"])
    return await workflow.approve(state, svc, body.approver, body.note)
