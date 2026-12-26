"""Deterministic (rule-based) extraction of disruption signals from a notice.

Used when LLM_PROVIDER=rules (the default, no API key needed) and as the fallback when an LLM call fails.
Every value it returns carries the sentence it came from, exactly as written in the document.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Optional

from app.schemas import Document, Signal
from app.services import guardrails
from app.services.quotes import split_sentences

NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "eleven": 11, "twelve": 12, "fourteen": 14, "fifteen": 15, "twenty": 20, "thirty": 30}

ISO = r"(\d{4}-\d{2}-\d{2})"
LONG_DATE = r"(\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{4})"
ISSUED = re.compile(rf"^(?:Date of issue|Issue date|Issued(?: on)?|Date)\s*:\s*(?:{ISO}|{LONG_DATE})", re.IGNORECASE)
EFFECTIVE = re.compile(rf"(?:with effect from|effective from|starting|from)\s+(?:{ISO}|{LONG_DATE})", re.IGNORECASE)
DAYS = re.compile(
    r"(?:delayed by|delay of|closed for|remain closed for|expect(?:ed)?(?: a)?|by)\s+"
    r"(?:(?P<word>[a-z]+)\s+\((?P<paren>\d+)\)|(?P<num>\d+)|(?P<word2>[a-z]+))[\s-]*(?:calendar\s+)?days?",
    re.IGNORECASE)
DAYS_HYPHEN = re.compile(r"(\d+)-day delay", re.IGNORECASE)

PORTS = {
    "Nhava Sheva": ["nhava sheva", "jnpt", "jawaharlal nehru port"],
    "Chennai": ["chennai port", "port of chennai", "chennai"],
    "Mundra": ["mundra"],
}


def parse_date(s: Optional[str]) -> Optional[date]:
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d %B %Y"):
        try:
            return datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            pass
    return None


def _days(m: re.Match) -> Optional[int]:
    if m.group("paren"):
        return int(m.group("paren"))
    if m.group("num"):
        return int(m.group("num"))
    w = (m.group("word2") or "").lower()
    return NUM_WORDS.get(w)


def delay_values(text: str) -> dict[int, str]:
    """Every different delay the notice states: {days: first sentence that says it}. Lines flagged as prompt
    injection are skipped. More than one value means the notice contradicts itself and a person must look."""
    found: dict[int, str] = {}
    for s in split_sentences(text):
        if guardrails.scan(s):
            continue
        for m in [*DAYS.finditer(s), *DAYS_HYPHEN.finditer(s)]:
            d = _days(m) if m.re is DAYS else int(m.group(1))
            if d:
                found.setdefault(d, s)
    return found


def source_kind(text: str) -> str:
    head = text[:600]
    if re.search(r"\b(GOVERNMENT OF|MINISTRY OF|PORT AUTHORITY|PUBLIC NOTICE|PORT TRUST)\b", head, re.IGNORECASE):
        return "official_authority"
    if re.search(r"OFFICIAL NOTICE", head, re.IGNORECASE):
        return "supplier_official"
    if re.search(r"^From:\s*\S+@", head, re.IGNORECASE | re.MULTILINE):
        return "email"
    return "informal"


def extract_signal(doc: Document, known_suppliers: list[str]) -> Signal:
    sents = split_sentences(doc.text)
    quotes: dict[str, str] = {}
    issued = start = None
    delay = None
    entity, entity_type = "", "unknown"
    event_type = "other"
    causes: list[str] = []
    low = doc.text.lower()

    for s in sents:
        if issued is None and (m := ISSUED.match(s)):
            issued = parse_date(m.group(1) or m.group(2))
            quotes["issued_at"] = s
    stated = delay_values(doc.text)
    if stated:
        # If the notice contradicts itself, show the worst case; step_resolve then pauses it for a person.
        delay = max(stated)
        quotes["delay_days"] = s = stated[delay]
        if (em := EFFECTIVE.search(s)):
            start = parse_date(em.group(1) or em.group(2))
            quotes["start_date"] = s

    # event type and causes
    if re.search(r"\b(closed|closure|shut)\b", low) and any(a in low for al in PORTS.values() for a in al):
        event_type = "port_closure"
    elif "congestion" in low:
        event_type = "port_congestion"
    elif re.search(r"(shipments|dispatch).{0,80}delayed|delay(ed)? (of|by) \d", low):
        event_type = "supplier_delay"
    if "cyclone" in low:
        causes.append("cyclone")
    if "flood" in low:
        causes.append("flood")
    if re.search(r"by order of the government|government order|government of", low):
        causes.append("government_order")
    if "strike" in low:
        causes.append("strike")

    # entity: a port for port events, else the supplier named in the notice
    if event_type in ("port_closure", "port_congestion"):
        for name, aliases in PORTS.items():
            if any(a in low for a in aliases):
                entity, entity_type = name, "port"
                quotes.setdefault("entity", next((s for s in sents if any(a in s.lower() for a in aliases)), ""))
                break
    if not entity:
        for sup in known_suppliers:
            if sup and sup.lower() in low:
                entity, entity_type = sup, "supplier"
                quotes["entity"] = next((s for s in sents if sup.lower() in s.lower()), "")
                break
    if event_type == "other" and entity_type == "supplier" and delay:
        event_type = "supplier_delay"
    if start is None:
        start = issued

    return Signal(document=doc.filename, source_kind=source_kind(doc.text), issued_at=issued,
                  event_type=event_type, entity_type=entity_type, entity=entity, delay_days=delay,
                  start_date=start, causes=causes, quotes={k: v for k, v in quotes.items() if v})
