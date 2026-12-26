"""The incident workflow: an explicit async state machine.

Steps run in order and the whole IncidentState is checkpointed to SQLite after each one:
  parse -> extract_signals -> resolve_conflicts -> match_pos -> ground_contracts -> compute_penalty
  -> select_backup -> gate -> (finalize | pause)
On approval, the saved state is loaded and only `finalize` runs, so no LLM call is ever repeated.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Awaitable, Callable

from app.adapters.erp_client import ERPClient, ERPUnavailable
from app.adapters.llm import LLMClient
from app.adapters.store import Store, now_iso
from app.config import settings
from app.schemas import (HITL, FinancialBreakdown, IncidentState, MitigationReport, Metrics, POFinancial,
                         RecommendedPlan, Status)
from app.services import guardrails, notice_rules, rules
from app.services.clauses import ground_contract
from app.services.contracts import ContractLibrary
from app.services.extract import extract_signal
from app.services.penalty import compute_penalty, convert, money
from app.services.suppliers import allocations_for, choose

log = logging.getLogger("supplyguard.workflow")

# Confidence deductions (start at 1.0). Tuned on the sample scenarios; documented in the README.
DEDUCT = {
    "conflict": 0.20,          # notices disagree -> a person should look
    "informal_only": 0.10,     # only emails / informal messages, no official notice
    "injection": 0.20,         # instruction-like text found in a document
    "llm_fallback": 0.05,      # an LLM answer failed verification; rules were used instead
    "missing_terms": 0.30,     # a contract or its penalty terms could not be found
    "no_backup": 0.15,         # a late PO has no on-time backup option
    "no_disruption": 0.70,     # could not tell what happened (no delay or entity found)
}


@dataclass
class Services:
    store: Store
    library: ContractLibrary
    erp: ERPClient
    llm: LLMClient


def _deduct(state: IncidentState, key: str, reason: str) -> None:
    state.confidence = round(max(0.0, state.confidence - DEDUCT[key]), 2)
    state.confidence_reasons.append(f"-{DEDUCT[key]:.2f} {reason}")


# ============================================================================= steps
async def step_parse(state: IncidentState, svc: Services) -> None:
    if not state.orders:
        state.orders = await svc.erp.purchase_orders()
    for doc in state.documents:
        for line in guardrails.scan(doc.text):
            state.guardrail_flags.append(f"{doc.filename}: suspicious instruction ignored: \"{line}\"")
    if state.guardrail_flags:
        docs = sorted({f.split(':')[0] for f in state.guardrail_flags})
        _deduct(state, "injection", f"instruction-like text found in {', '.join(docs)}; it was ignored and flagged")


async def step_extract(state: IncidentState, svc: Services) -> None:
    suppliers = sorted({p.supplier_name for p in state.orders if p.supplier_name})
    for doc in state.documents:
        sig, usage = await extract_signal(svc.llm, doc, suppliers)
        state.tokens_in += usage["tokens_in"]
        state.tokens_out += usage["tokens_out"]
        state.llm_calls += usage["calls"]
        state.llm_steps += int(svc.llm.enabled)
        state.llm_fallbacks += int(bool(usage["fallback"]))
        if usage["fallback"]:
            _deduct(state, "llm_fallback", f"{doc.filename}: LLM answer failed checks ({usage['fallback'][:120]}); "
                                           f"rule-based extraction used")
        state.signals.append(sig)


async def step_resolve(state: IncidentState, svc: Services) -> None:
    disruption, alerts, _ = rules.resolve(state.signals)
    state.disruption, state.conflicts = disruption, alerts
    for doc, sig in zip(state.documents, state.signals):
        alert = rules.self_contradiction(sig, notice_rules.delay_values(doc.text))
        if alert:
            state.conflicts = [*state.conflicts, alert]
            _deduct(state, "conflict", f"{doc.filename} states different delays "
                                       f"({', '.join(x.value for x in alert.sources)}); a person must confirm")
    if disruption is None:
        _deduct(state, "no_disruption", "could not find a delay and an affected port or supplier in the notices")
        return
    for a in alerts:
        _deduct(state, "conflict", f"notices disagree about {a.entity} ({a.field}); used {a.chosen_value}")
    if state.signals and all(s.source_kind in ("email", "informal") for s in state.signals):
        _deduct(state, "informal_only", "only informal sources (email); no official notice")


async def step_match(state: IncidentState, svc: Services) -> None:
    if state.disruption:
        state.affected = rules.affected_orders(state.orders, state.disruption)


async def step_ground(state: IncidentState, svc: Services) -> None:
    po_by_id = {p.po_id: p for p in state.orders}
    for cid in sorted({po_by_id[a["po_id"]].contract_id for a in state.affected}):
        contract = svc.library.get(cid)
        if contract is None:
            _deduct(state, "missing_terms", f"contract {cid} not found in the contract library")
            continue
        terms, usage = await ground_contract(svc.llm, contract)
        state.tokens_in += usage["tokens_in"]
        state.tokens_out += usage["tokens_out"]
        state.llm_calls += usage["calls"]
        state.llm_steps += int(svc.llm.enabled)
        state.llm_fallbacks += int(bool(usage["fallback"]))
        if usage["fallback"]:
            _deduct(state, "llm_fallback", f"{cid}: LLM answer failed checks; rule-based extraction used")
        if terms is None:
            _deduct(state, "missing_terms", f"{cid}: penalty terms not found ({'; '.join(usage['problems'])})")
            continue
        state.contract_terms[cid] = terms


async def step_penalty(state: IncidentState, svc: Services) -> None:
    fx = settings.fx_to_inr
    po_by_id = {p.po_id: p for p in state.orders}
    rows: list[POFinancial] = []
    for a in state.affected:
        po = po_by_id[a["po_id"]]
        terms = state.contract_terms.get(po.contract_id)
        if terms is None:
            continue
        fm, fm_why = rules.force_majeure(state.disruption, terms)
        rate_amt = convert(terms.rate_value, terms.rate_currency, po.currency, fx) \
            if terms.rate_type == "fixed_per_day" else None
        cap_amt = convert(terms.cap_value, terms.cap_currency, po.currency, fx) \
            if terms.cap_type == "fixed_amount" and terms.cap_value is not None else None
        r = compute_penalty(late_days=a["late_days"], grace_days=terms.grace_days, rate_type=terms.rate_type,
                            rate_value=terms.rate_value, po_value=po.value, cap_type=terms.cap_type,
                            cap_value=terms.cap_value, force_majeure=fm, rate_amount_in_po_currency=rate_amt,
                            cap_amount_in_po_currency=cap_amt, currency=po.currency)
        rate_desc = (f"{terms.rate_value}% of PO value per day" if terms.rate_type == "percent_of_po_value_per_day"
                     else f"{terms.rate_currency or po.currency} {terms.rate_value} per day")
        rows.append(POFinancial(
            po_id=po.po_id, contract_id=po.contract_id, currency=po.currency, po_value=money(po.value),
            original_due=po.required_by, new_delivery=a["new_delivery"], late_days=a["late_days"],
            grace_days=terms.grace_days, chargeable_days=r.chargeable_days, rate_description=rate_desc,
            uncapped_penalty=r.uncapped, cap=r.cap, force_majeure=fm, penalty=r.penalty,
            penalty_inr=money(convert(r.penalty, po.currency, "INR", fx)), backup_cost=Decimal("0.00"),
            backup_cost_inr=Decimal("0.00"),
            explanation=f"{r.explanation}. Force majeure: {fm_why}."))
    state.financial = FinancialBreakdown(base_penalty=money(sum((x.penalty_inr for x in rows), Decimal(0))),
                                         backup_cost=Decimal("0.00"), total_exposure=Decimal("0.00"),
                                         fx_rates_to_inr=fx, per_po=rows)


async def step_backup(state: IncidentState, svc: Services) -> None:
    fx = settings.fx_to_inr
    po_by_id = {p.po_id: p for p in state.orders}
    late = sorted((po_by_id[a["po_id"]] for a in state.affected), key=lambda p: (p.required_by, p.po_id))
    stock_used: dict[tuple, int] = {}      # (warehouse, sku) -> qty already used in this incident
    vendor_left: dict[tuple, int] = {}     # (vendor_id, sku) -> qty still available
    allocations, cover, unresolved = [], [], []
    extra_by_po: dict[str, Decimal] = {}
    erp_before = svc.erp.retries
    for po in late:
        free = await svc.erp.free_stock(po.warehouse_id, po.sku)
        key = (po.warehouse_id, po.sku)
        usable = max(0, free - stock_used.get(key, 0))
        take = min(usable, po.quantity)
        stock_used[key] = stock_used.get(key, 0) + take
        if take:
            cover.append({"po_id": po.po_id, "warehouse_id": po.warehouse_id, "sku": po.sku, "quantity": take})
        need = po.quantity - take
        if need == 0:
            extra_by_po[po.po_id] = Decimal(0)
            continue
        vendors = await svc.erp.vendors(po.sku)
        for v in vendors:
            vendor_left.setdefault((v.vendor_id, v.sku), v.available_qty)
        available = {v.vendor_id: vendor_left[(v.vendor_id, v.sku)] for v in vendors}
        opt = choose(need, vendors, available, state.as_of, po.required_by, po.currency, fx)
        if opt is None:
            unresolved.append(po.po_id)
            _deduct(state, "no_backup", f"{po.po_id}: no backup vendor can deliver {need} units by {po.required_by}")
            continue
        for v, q in opt.allocations:
            vendor_left[(v.vendor_id, v.sku)] -= q
        allocs = allocations_for(po, opt, state.as_of, fx)
        allocations += allocs
        extra_by_po[po.po_id] = sum((x.extra_cost for x in allocs), Decimal(0))
    state.erp_retries += svc.erp.retries - erp_before

    total_extra_inr = Decimal(0)
    for row in state.financial.per_po if state.financial else []:
        extra = extra_by_po.get(row.po_id, Decimal(0))
        row.backup_cost = money(extra)
        row.backup_cost_inr = money(convert(extra, row.currency, "INR", fx))
        total_extra_inr += row.backup_cost_inr
    if state.financial:
        state.financial.backup_cost = money(total_extra_inr)
        state.financial.total_exposure = money(state.financial.base_penalty + total_extra_inr)

    if not state.affected:
        summary = "No purchase order will be late, so no action is needed."
    else:
        parts = []
        for po in late:
            bits = [f"use {c['quantity']} from warehouse {c['warehouse_id']}" for c in cover if c["po_id"] == po.po_id]
            bits += [f"buy {a.quantity} from {a.vendor_name} (arrives {a.arrival_date})"
                     for a in allocations if a.po_id == po.po_id]
            if po.po_id in unresolved:
                bits.append("no on-time backup found, needs a manual decision")
            parts.append(f"{po.po_id}: " + " + ".join(bits))
        summary = "; ".join(parts)
    state.plan = RecommendedPlan(summary=summary, allocations=allocations, warehouse_cover=cover,
                                 unresolved_pos=unresolved, extra_cost_inr=money(total_extra_inr),
                                 latest_arrival=max((a.arrival_date for a in allocations), default=None))


async def step_gate(state: IncidentState, svc: Services) -> None:
    reasons = []
    exposure = state.financial.total_exposure if state.financial else Decimal(0)
    if exposure > settings.hitl_exposure_inr:
        reasons.append(f"total exposure INR {exposure:,} is above INR {settings.hitl_exposure_inr:,}")
    if state.confidence < settings.hitl_min_confidence:
        reasons.append(f"confidence {state.confidence:.2f} is below {settings.hitl_min_confidence:.2f}")
    state.hitl = HITL(required=bool(reasons), reasons=reasons)
    state.status = Status.PAUSED_HITL_REQUIRED if reasons else Status.COMPLETED


STEPS: list[tuple[str, Callable[[IncidentState, Services], Awaitable[None]]]] = [
    ("parse", step_parse), ("extract_signals", step_extract), ("resolve_conflicts", step_resolve),
    ("match_pos", step_match), ("ground_contracts", step_ground), ("compute_penalty", step_penalty),
    ("select_backup", step_backup), ("gate", step_gate),
]


# ============================================================================= report
def build_report(state: IncidentState) -> MitigationReport:
    cost = (Decimal(state.tokens_in) * settings.llm_price_in_per_m
            + Decimal(state.tokens_out) * settings.llm_price_out_per_m) / Decimal(1_000_000)
    used = {po.contract_id for po in state.orders if po.po_id in {a["po_id"] for a in state.affected}}
    citations = [c for cid, t in sorted(state.contract_terms.items()) if cid in used for c in t.citations]
    return MitigationReport(
        incident_id=state.incident_id, status=state.status, confidence_score=state.confidence,
        affected_pos=[a["po_id"] for a in state.affected], financial_breakdown=state.financial,
        recommended_plan=state.plan, citations=citations, conflict_alerts=state.conflicts,
        metrics=Metrics(latency_ms=state.latency_ms, total_tokens=state.tokens_in + state.tokens_out,
                        estimated_cost_usd=float(round(cost, 6)), llm_calls=state.llm_calls,
                        llm_steps=state.llm_steps, llm_fallbacks=state.llm_fallbacks,
                        erp_retries=state.erp_retries),
        disruption=state.disruption, confidence_reasons=state.confidence_reasons,
        guardrail_flags=state.guardrail_flags, hitl=state.hitl, extraction_mode=state.extraction_mode,
        contract_terms=[t.model_dump(mode="json", exclude={"citations", "fm_covered_text", "fm_excluded_text"})
                        for cid, t in sorted(state.contract_terms.items()) if cid in used],
        created_at=state.created_at, error=state.error)


async def _save(state: IncidentState, svc: Services, step: str) -> None:
    sj = state.model_dump_json()
    await svc.store.checkpoint(state.incident_id, step, sj)
    await svc.store.save_incident(state.incident_id, state.status.value, build_report(state).model_dump_json(), sj)


async def run(state: IncidentState, svc: Services) -> MitigationReport:
    t0 = time.perf_counter()
    try:
        for name, fn in STEPS:
            if name in state.steps_done:      # resume-safe: never redo a finished step
                continue
            await fn(state, svc)
            state.steps_done.append(name)
            state.latency_ms = int((time.perf_counter() - t0) * 1000)
            await _save(state, svc, name)
    except ERPUnavailable as e:
        state.status, state.error = Status.FAILED, f"ERP unavailable: {e}"
    except Exception as e:  # never crash the API: record the failure
        log.exception("incident %s failed", state.incident_id)
        state.status, state.error = Status.FAILED, f"{type(e).__name__}: {e}"
    state.latency_ms = int((time.perf_counter() - t0) * 1000)
    if state.status == Status.COMPLETED:
        state.steps_done.append("finalize")
    await _save(state, svc, "finalize" if state.status == Status.COMPLETED else state.status.value.lower())
    return build_report(state)


async def approve(state: IncidentState, svc: Services, approver: str, note: str) -> MitigationReport:
    """Resume a paused incident from its saved state. Only the final step runs: no extraction, no LLM call."""
    state.hitl.approved_by = approver
    state.hitl.approved_at = now_iso()
    state.hitl.note = note
    state.status = Status.COMPLETED
    state.steps_done.append("finalize")
    await _save(state, svc, "finalize (approved)")
    return build_report(state)
