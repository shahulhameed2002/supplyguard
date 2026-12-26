"""Unit tests for the deterministic parts: Decimal maths, conflict rules, PO matching, force majeure, suppliers."""
from datetime import date
from decimal import Decimal

import pytest

from app.schemas import ContractTerms, Disruption, PurchaseOrder, Signal, Vendor
from app.services import rules
from app.services.penalty import compute_penalty, convert
from app.services.suppliers import choose

FX = {"INR": Decimal("1"), "USD": Decimal("85")}


# ----------------------------------------------------------------------------- penalty
def test_fixed_rate_with_grace():
    r = compute_penalty(late_days=3, grace_days=2, rate_type="fixed_per_day", rate_value=Decimal("25000"),
                        po_value=Decimal("520000"), cap_type="percent_of_po_value", cap_value=Decimal("10"),
                        force_majeure=False)
    assert r.chargeable_days == 1 and r.penalty == Decimal("25000.00")


def test_cap_is_applied():
    r = compute_penalty(late_days=5, grace_days=2, rate_type="fixed_per_day", rate_value=Decimal("25000"),
                        po_value=Decimal("520000"), cap_type="percent_of_po_value", cap_value=Decimal("10"),
                        force_majeure=False)
    assert r.uncapped == Decimal("75000.00") and r.penalty == Decimal("52000.00")


def test_percent_rate_and_exact_cap():
    r = compute_penalty(late_days=13, grace_days=3, rate_type="percent_of_po_value_per_day", rate_value=Decimal("1"),
                        po_value=Decimal("2280000"), cap_type="percent_of_po_value", cap_value=Decimal("10"),
                        force_majeure=False)
    assert r.penalty == Decimal("228000.00")


def test_inside_grace_is_zero():
    r = compute_penalty(late_days=2, grace_days=2, rate_type="fixed_per_day", rate_value=Decimal("25000"),
                        po_value=Decimal("1"), cap_type="none", cap_value=None, force_majeure=False)
    assert r.chargeable_days == 0 and r.penalty == Decimal("0.00")


def test_force_majeure_waives():
    r = compute_penalty(late_days=10, grace_days=1, rate_type="fixed_per_day", rate_value=Decimal("400"),
                        po_value=Decimal("44000"), cap_type="fixed_amount", cap_value=Decimal("8000"),
                        force_majeure=True)
    assert r.penalty == Decimal("0.00") and r.uncapped == Decimal("3600.00")


def test_decimal_has_no_float_error_and_rounds_half_up():
    r = compute_penalty(late_days=4, grace_days=1, rate_type="percent_of_po_value_per_day", rate_value=Decimal("0.1"),
                        po_value=Decimal("0.35"), cap_type="none", cap_value=None, force_majeure=False)
    assert r.penalty == Decimal("0.00")   # 0.35 * 0.1% * 3 = 0.00105 -> 0.00
    r = compute_penalty(late_days=2, grace_days=1, rate_type="fixed_per_day", rate_value=Decimal("0.005"),
                        po_value=Decimal("1"), cap_type="none", cap_value=None, force_majeure=False)
    assert r.penalty == Decimal("0.01")   # half up


def test_negative_days_rejected():
    with pytest.raises(ValueError):
        compute_penalty(late_days=-1, grace_days=0, rate_type="fixed_per_day", rate_value=Decimal("1"),
                        po_value=Decimal("1"), cap_type="none", cap_value=None, force_majeure=False)


def test_convert_usd():
    assert convert(Decimal("1000"), "USD", "INR", FX) == Decimal("85000")


# ----------------------------------------------------------------------------- conflicts
def _sig(doc, kind, issued, delay, event="port_closure"):
    return Signal(document=doc, source_kind=kind, issued_at=date.fromisoformat(issued), event_type=event,
                  entity_type="port", entity="Nhava Sheva", delay_days=delay, start_date=date.fromisoformat(issued),
                  quotes={"delay_days": f"{delay} days"})


def test_newer_official_notice_beats_older_email():
    d, alerts, w = rules.resolve([_sig("email.txt", "email", "2026-02-27", 2, "port_congestion"),
                                  _sig("notice.pdf", "official_authority", "2026-03-01", 7)])
    assert d.delay_days == 7 and w.document == "notice.pdf"
    assert len(alerts) == 1 and "delay_days" in alerts[0].field


def test_same_authority_newest_wins():
    d, alerts, _ = rules.resolve([_sig("a", "email", "2026-03-01", 3), _sig("b", "email", "2026-03-02", 4)])
    assert d.delay_days == 4 and len(alerts) == 1


def test_agreeing_sources_no_conflict():
    _, alerts, _ = rules.resolve([_sig("a", "email", "2026-03-01", 7), _sig("b", "official_authority",
                                                                          "2026-03-01", 7)])
    assert alerts == []


# ----------------------------------------------------------------------------- PO matching
def _po(**kw):
    base = dict(po_id="PO-1", contract_id="C", sku="X", quantity=10, unit_price="10", inbound_unit_cost="5",
                supplier_name="Orion Bearings", origin_port="Nhava Sheva", inbound_eta="2026-03-05",
                required_by="2026-03-07")
    base.update(kw)
    return PurchaseOrder(**base)


def test_closure_waits_for_reopening():
    d = Disruption(event_type="port_closure", entity_type="port", entity="Nhava Sheva", delay_days=10,
                   start_date=date(2026, 3, 2))
    out = rules.affected_orders([_po(), _po(po_id="PO-2", inbound_eta="2026-03-20", required_by="2026-03-25")], d)
    assert out == [{"po_id": "PO-1", "new_delivery": "2026-03-12", "late_days": 5}]


def test_supplier_delay_shifts_eta_and_on_time_po_is_not_affected():
    d = Disruption(event_type="supplier_delay", entity_type="supplier", entity="Orion Bearings", delay_days=4,
                   start_date=date(2026, 3, 1))
    out = rules.affected_orders([_po(), _po(po_id="PO-2", required_by="2026-03-20")], d)
    assert [o["po_id"] for o in out] == ["PO-1"] and out[0]["late_days"] == 2


# ----------------------------------------------------------------------------- force majeure
TERMS = ContractTerms(contract_id="C", doc_name="c.pdf", rate_type="fixed_per_day", rate_value=Decimal(1),
                      grace_days=0, cap_type="none",
                      fm_covered_text="including cyclones, floods and earthquakes, closure of ports by order of a "
                                      "government or port authority, war and epidemics",
                      fm_excluded_text="Force Majeure shall not include port congestion, delays caused by "
                                       "sub-suppliers or carriers, or shortage of materials.")


@pytest.mark.parametrize("event,causes,expected", [
    ("port_closure", ["government_order"], True),
    ("port_closure", ["cyclone"], True),
    ("port_congestion", [], False),
    ("supplier_delay", [], False),
])
def test_force_majeure(event, causes, expected):
    d = Disruption(event_type=event, entity_type="port", entity="X", delay_days=3, start_date=date(2026, 3, 1),
                   causes=causes)
    assert rules.force_majeure(d, TERMS)[0] is expected


# ----------------------------------------------------------------------------- suppliers
def _v(vid, price, qty, lead, freight="0"):
    return Vendor(vendor_id=vid, name=vid, sku="X", unit_price=Decimal(price), available_qty=qty,
                  lead_time_days=lead, freight=Decimal(freight))


def test_cheapest_on_time_single_vendor():
    vs = [_v("A", "195", 3000, 3, "4000"), _v("B", "188", 2500, 5, "2500"), _v("C", "210", 9999, 2, "6000")]
    opt = choose(1500, vs, {v.vendor_id: v.available_qty for v in vs}, date(2026, 3, 2), date(2026, 3, 7), "INR", FX)
    assert [(v.vendor_id, q) for v, q in opt.allocations] == [("B", 1500)] and opt.total == Decimal("284500")


def test_late_vendor_excluded():
    vs = [_v("A", "100", 3000, 9), _v("B", "150", 3000, 1)]
    opt = choose(10, vs, {"A": 3000, "B": 3000}, date(2026, 3, 2), date(2026, 3, 5), "INR", FX)
    assert opt.allocations[0][0].vendor_id == "B"


def test_two_vendor_split_when_no_single_has_stock():
    vs = [_v("S", "1320", 700, 3, "6000"), _v("M", "1300", 600, 3, "5000")]
    opt = choose(1200, vs, {"S": 700, "M": 600}, date(2026, 3, 2), date(2026, 3, 9), "INR", FX)
    assert sorted((v.vendor_id, q) for v, q in opt.allocations) == [("M", 600), ("S", 600)]
    assert opt.total == Decimal("1583000")


def test_no_option():
    vs = [_v("S", "1", 5, 1)]
    assert choose(100, vs, {"S": 5}, date(2026, 3, 2), date(2026, 3, 9), "INR", FX) is None
