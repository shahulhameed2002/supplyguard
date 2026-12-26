"""Deterministic penalty maths with Decimal. The LLM never calculates: it only supplies quoted terms,
and these pure functions turn them into money."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

CENT = Decimal("0.01")


def money(x: Decimal) -> Decimal:
    return Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)


def convert(amount: Decimal, from_cur: Optional[str], to_cur: str, fx_to_inr: dict[str, Decimal]) -> Decimal:
    """Convert via INR using fixed rates from settings."""
    from_cur = (from_cur or to_cur).upper()
    if from_cur == to_cur.upper():
        return Decimal(amount)
    if from_cur not in fx_to_inr or to_cur.upper() not in fx_to_inr:
        raise ValueError(f"no FX rate for {from_cur} -> {to_cur}")
    return Decimal(amount) * fx_to_inr[from_cur] / fx_to_inr[to_cur.upper()]


@dataclass(frozen=True)
class PenaltyResult:
    chargeable_days: int
    daily_amount: Decimal
    uncapped: Decimal
    cap: Optional[Decimal]
    penalty: Decimal
    explanation: str


def compute_penalty(*, late_days: int, grace_days: int, rate_type: str, rate_value: Decimal,
                    po_value: Decimal, cap_type: str, cap_value: Optional[Decimal],
                    force_majeure: bool, rate_amount_in_po_currency: Optional[Decimal] = None,
                    cap_amount_in_po_currency: Optional[Decimal] = None, currency: str = "INR") -> PenaltyResult:
    """penalty = 0 if force majeure, else min(cap, max(0, late - grace) * daily_amount).

    rate_type "fixed_per_day": daily_amount = rate (already converted to the PO currency).
    rate_type "percent_of_po_value_per_day": daily_amount = po_value * rate / 100.
    cap_type "percent_of_po_value": cap = po_value * cap / 100; "fixed_amount": cap as given; "none": no cap.
    """
    if late_days < 0 or grace_days < 0:
        raise ValueError("days cannot be negative")
    chargeable = max(0, late_days - grace_days)
    if rate_type == "fixed_per_day":
        daily = Decimal(rate_amount_in_po_currency if rate_amount_in_po_currency is not None else rate_value)
    elif rate_type == "percent_of_po_value_per_day":
        daily = Decimal(po_value) * Decimal(rate_value) / Decimal(100)
    else:
        raise ValueError(f"unknown rate_type {rate_type}")
    uncapped = daily * chargeable
    cap: Optional[Decimal] = None
    if cap_type == "percent_of_po_value" and cap_value is not None:
        cap = Decimal(po_value) * Decimal(cap_value) / Decimal(100)
    elif cap_type == "fixed_amount" and cap_value is not None:
        cap = Decimal(cap_amount_in_po_currency if cap_amount_in_po_currency is not None else cap_value)
    penalty = min(uncapped, cap) if cap is not None else uncapped

    parts = [f"late {late_days} d - grace {grace_days} d = {chargeable} chargeable d",
             f"{chargeable} x {money(daily)} {currency}/day = {money(uncapped)} {currency}"]
    if cap is not None:
        parts.append(f"cap {money(cap)} {currency}" + (" (applied)" if uncapped > cap else " (not reached)"))
    if force_majeure:
        penalty = Decimal(0)
        parts.append("force majeure applies, so the penalty is waived")
    return PenaltyResult(chargeable, money(daily), money(uncapped), money(cap) if cap is not None else None,
                         money(penalty), "; ".join(parts))
