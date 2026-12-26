"""Deterministic business rules: conflict resolution, affected-PO matching and the force-majeure test.
No LLM is involved in anything in this file."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from app.schemas import ConflictAlert, ConflictSource, ContractTerms, Disruption, PurchaseOrder, Signal
from app.services.quotes import norm

AUTHORITY_RANK = {"official_authority": 3, "supplier_official": 2, "email": 1, "informal": 0}
RESOLUTION_RULE = ("Newer, more authoritative source wins: official authority > supplier official notice > "
                   "email > informal; on equal authority the latest issue date wins.")


# ----------------------------------------------------------------------------- conflicts
def _rank(s: Signal) -> tuple:
    return (AUTHORITY_RANK.get(s.source_kind, 0), s.issued_at or date.min)


def resolve(signals: list[Signal]) -> tuple[Optional[Disruption], list[ConflictAlert], Optional[Signal]]:
    """Pick the winning signal and report every disagreement about the same entity."""
    usable = [s for s in signals if s.delay_days and s.entity]
    if not usable:
        return None, [], None
    winner = max(usable, key=_rank)
    same = [s for s in usable if s.entity.lower() == winner.entity.lower()]
    alerts: list[ConflictAlert] = []
    differing = [f for f in ("delay_days", "event_type") if len({getattr(s, f) for s in same}) > 1]
    if differing:   # one alert per entity, listing every source and what it said
        alerts.append(ConflictAlert(
            field=", ".join(differing), entity=winner.entity,
            sources=[ConflictSource(document=s.document, source_kind=s.source_kind,
                                    issued_at=s.issued_at.isoformat() if s.issued_at else None,
                                    value=f"{s.delay_days} days ({s.event_type})",
                                    quote=s.quotes.get("delay_days", ""))
                     for s in sorted(same, key=_rank, reverse=True)],
            chosen_value=f"{winner.delay_days} days ({winner.event_type}) from {winner.document}",
            resolution_rule=RESOLUTION_RULE))
    d = Disruption(event_type=winner.event_type, entity_type=winner.entity_type, entity=winner.entity,
                   delay_days=winner.delay_days, start_date=winner.start_date or winner.issued_at or date.today(),
                   causes=sorted(set(winner.causes)), source_document=winner.document)
    return d, alerts, winner


def self_contradiction(sig: Signal, stated: dict[int, str]) -> Optional[ConflictAlert]:
    """One notice that states two or more different delays, e.g. "1 day" in one line and "5 days" in another."""
    if len(stated) < 2:
        return None
    return ConflictAlert(
        field="delay_days", entity=sig.entity or sig.document,
        sources=[ConflictSource(document=sig.document, source_kind=sig.source_kind,
                                issued_at=sig.issued_at.isoformat() if sig.issued_at else None,
                                value=f"{days} days", quote=quote)
                 for days, quote in sorted(stated.items(), reverse=True)],
        chosen_value=f"{sig.delay_days} days from {sig.document}",
        resolution_rule="The notice contradicts itself, so a person must confirm the delay.")


# ----------------------------------------------------------------------------- affected POs
def new_delivery_date(po: PurchaseOrder, d: Disruption) -> date:
    """Port closure: cargo waits until the port reopens. Any other delay: the ETA moves by the delay."""
    if d.event_type == "port_closure":
        reopen = d.start_date + timedelta(days=d.delay_days)
        return max(po.inbound_eta, reopen)
    return po.inbound_eta + timedelta(days=d.delay_days)


def po_matches(po: PurchaseOrder, d: Disruption) -> bool:
    if po.status.upper() != "OPEN":
        return False
    if d.entity_type == "port":
        hit = po.origin_port.lower() == d.entity.lower()
    elif d.entity_type == "supplier":
        hit = d.entity.lower() in (po.supplier_name.lower(), po.supplier_id.lower())
    else:
        hit = False
    if not hit:
        return False
    if d.event_type == "port_closure":
        reopen = d.start_date + timedelta(days=d.delay_days)
        return d.start_date <= po.inbound_eta < reopen
    return po.inbound_eta >= d.start_date


def affected_orders(orders: list[PurchaseOrder], d: Disruption) -> list[dict]:
    out = []
    for po in orders:
        if not po_matches(po, d):
            continue
        new = new_delivery_date(po, d)
        late = (new - po.required_by).days
        if late > 0:
            out.append({"po_id": po.po_id, "new_delivery": new.isoformat(), "late_days": late})
    return out


# ----------------------------------------------------------------------------- force majeure
EVENT_TERMS = {"port_closure": ["closure of port", "port closure"], "port_congestion": ["port congestion"],
               "supplier_delay": ["sub-supplier"], "other": []}
CAUSE_TERMS = {"cyclone": ["cyclone"], "flood": ["flood"], "government_order": ["government"],
               "strike": ["strike"]}


def force_majeure(d: Disruption, terms: ContractTerms) -> tuple[bool, str]:
    """FM applies when the event or its cause is named in the FM definition and nothing about it is excluded."""
    tags = list(EVENT_TERMS.get(d.event_type, []))
    for c in d.causes:
        tags += CAUSE_TERMS.get(c, [])
    covered_txt, excluded_txt = norm(terms.fm_covered_text), norm(terms.fm_excluded_text)
    covered = [t for t in tags if t in covered_txt]
    excluded = [t for t in tags if t in excluded_txt]
    if excluded:
        return False, f"excluded by the contract ({', '.join(excluded)})"
    if covered:
        return True, f"covered by the force-majeure definition ({', '.join(covered)})"
    return False, "event not listed as force majeure"
