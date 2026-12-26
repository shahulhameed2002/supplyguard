"""Backup supplier selection: cheapest on-time option; a 2-vendor split only when no single vendor has
enough stock. Warehouse stock is used first. Stock used for one PO is not offered again for the next PO."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from itertools import combinations
from typing import Optional

from app.schemas import Allocation, PurchaseOrder, Vendor
from app.services.penalty import convert, money


@dataclass
class Option:
    allocations: list[tuple[Vendor, int]]
    total: Decimal          # purchase cost incl. freight, in the PO currency
    latest_arrival: date


def _cost(v: Vendor, qty: int, po_cur: str, fx: dict) -> Decimal:
    return convert(v.unit_price * qty + v.freight, v.currency, po_cur, fx)


def choose(need: int, vendors: list[Vendor], available: dict[str, int], as_of: date, deadline: date,
           po_cur: str, fx: dict) -> Optional[Option]:
    feasible = [v for v in vendors
                if available.get(v.vendor_id, 0) > 0 and as_of + timedelta(days=v.lead_time_days) <= deadline]
    arrival = lambda v: as_of + timedelta(days=v.lead_time_days)  # noqa: E731

    singles = [Option([(v, need)], _cost(v, need, po_cur, fx), arrival(v))
               for v in feasible if available[v.vendor_id] >= need]
    if singles:
        return min(singles, key=lambda o: (o.total, o.latest_arrival, o.allocations[0][0].vendor_id))

    pairs = []
    for a, b in combinations(feasible, 2):
        cheap, other = sorted((a, b), key=lambda v: (convert(v.unit_price, v.currency, po_cur, fx), v.vendor_id))
        q1 = min(available[cheap.vendor_id], need)
        q2 = need - q1
        if q2 <= 0 or available[other.vendor_id] < q2:
            continue
        total = _cost(cheap, q1, po_cur, fx) + _cost(other, q2, po_cur, fx)
        pairs.append(Option([(cheap, q1), (other, q2)], total, max(arrival(cheap), arrival(other))))
    if pairs:
        return min(pairs, key=lambda o: (o.total, o.latest_arrival))
    return None


def allocations_for(po: PurchaseOrder, opt: Option, as_of: date, fx: dict) -> list[Allocation]:
    out = []
    for v, qty in opt.allocations:
        cost = _cost(v, qty, po.currency, fx)
        out.append(Allocation(
            po_id=po.po_id, vendor_id=v.vendor_id, vendor_name=v.name, quantity=qty,
            unit_price=convert(v.unit_price, v.currency, po.currency, fx), currency=po.currency,
            freight=convert(v.freight, v.currency, po.currency, fx),
            arrival_date=as_of + timedelta(days=v.lead_time_days), purchase_cost=money(cost),
            extra_cost=money(cost - po.inbound_unit_cost * qty)))
    return out
