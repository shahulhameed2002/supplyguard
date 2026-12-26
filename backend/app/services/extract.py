"""Step: extract one disruption Signal per notice (LLM call 1), with verification and rule-based fallback."""
from __future__ import annotations

import logging
import re
from datetime import date
from typing import Optional

from app.adapters.llm import LLMClient, LLMError
from app.schemas import Document, Signal
from app.services import guardrails, notice_rules
from app.services.guardrails import wrap_untrusted
from app.services.prompts import SIGNAL_SCHEMA, SIGNAL_SYSTEM
from app.services.quotes import quote_in, value_in_quote, whole_sentence

log = logging.getLogger("supplyguard.extract")


def _date(s: Optional[str]) -> Optional[date]:
    try:
        return date.fromisoformat(s) if s else None
    except ValueError:
        return notice_rules.parse_date(s)


def _date_in_quote(d: Optional[date], quote: str) -> bool:
    if d is None:
        return True
    found = [notice_rules.parse_date(m.group(0)) for m in
             re.finditer(rf"{notice_rules.ISO}|{notice_rules.LONG_DATE}", quote)]
    return d in found


def normalise_entity(entity: str, entity_type: str, suppliers: list[str]) -> str:
    low = (entity or "").lower()
    if entity_type == "port":
        for name, aliases in notice_rules.PORTS.items():
            if any(a in low for a in aliases) or name.lower() in low:
                return name
    for s in suppliers:
        if s and (s.lower() in low or low in s.lower()):
            return s
    return entity


def verify_llm_signal(data: dict, doc: Document, suppliers: list[str]) -> tuple[Optional[Signal], list[str]]:
    """Check every value against its quote and the quote against the document. Returns (signal, problems)."""
    problems = []
    text = doc.text
    suspicious = guardrails.scan(text)
    for field in ("delay_quote", "entity_quote"):
        if not data.get(field) or not quote_in(data[field], text):
            problems.append(f"{field} not found verbatim in {doc.filename}")
    for field in ("issued_at_quote", "start_quote"):
        if data.get(field) and not quote_in(data[field], text):
            problems.append(f"{field} not found verbatim in {doc.filename}")
    for field in ("delay_quote", "entity_quote", "issued_at_quote", "start_quote"):
        q = data.get(field) or ""
        if q and any(quote_in(q, line) or quote_in(line, q) for line in suspicious):
            problems.append(f"{field} comes from a flagged (instruction-like) line")
    delay, dq = data.get("delay_days"), data.get("delay_quote") or ""
    sentence = whole_sentence(dq, text)
    if not isinstance(delay, int) or delay <= 0:
        problems.append("delay_days must be a positive number of days")
    elif not value_in_quote(delay, dq) or not re.search(r"\bdays?\b", sentence, re.IGNORECASE):
        problems.append(f"delay_days ({delay}) is not stated in days in its quote: {dq[:80]!r}")
    ent, eq = data.get("entity", "") or "", (data.get("entity_quote", "") or "").lower()
    canonical = normalise_entity(ent, data.get("entity_type", "unknown"), suppliers)
    names = [ent.lower(), canonical.lower()] + notice_rules.PORTS.get(canonical, [])
    if not ent or not any(n and n in eq for n in names):
        problems.append("entity is not named in its quote")
    issued, start = _date(data.get("issued_at")), _date(data.get("start_date"))
    if not _date_in_quote(issued, data.get("issued_at_quote", "")):
        problems.append("issued_at is not stated in its quote")
    if not _date_in_quote(start, data.get("start_quote", "")):
        problems.append("start_date is not stated in its quote")
    if problems:
        return None, problems
    entity = normalise_entity(data.get("entity", ""), data.get("entity_type", "unknown"), suppliers)
    return Signal(document=doc.filename, source_kind=data["source_kind"], issued_at=issued,
                  event_type=data["event_type"], entity_type=data["entity_type"], entity=entity,
                  delay_days=int(data["delay_days"]), start_date=start or issued,
                  causes=[c for c in data.get("causes", []) if c != "other"],
                  quotes={"issued_at": data.get("issued_at_quote", ""), "entity": data.get("entity_quote", ""),
                          "delay_days": sentence, "start_date": data.get("start_quote", "")}), []


async def extract_signal(llm: LLMClient, doc: Document, suppliers: list[str]) -> tuple[Signal, dict]:
    """Returns (signal, usage) where usage = {"tokens_in", "tokens_out", "calls", "fallback": reason or None}."""
    usage = {"tokens_in": 0, "tokens_out": 0, "calls": 0, "fallback": None}
    if llm.enabled:
        user = (f"Known ports: {', '.join(notice_rules.PORTS)}. Known suppliers: {', '.join(suppliers)}.\n"
                f"Extract the disruption facts from this notice.\n\n{wrap_untrusted(doc.filename, doc.text)}")
        try:
            data, tin, tout = await llm.complete_json(SIGNAL_SYSTEM, user, SIGNAL_SCHEMA, "disruption_signal")
            usage.update(tokens_in=tin, tokens_out=tout, calls=1)
            sig, problems = verify_llm_signal(data, doc, suppliers)
            if sig:
                return sig, usage
            usage["fallback"] = "; ".join(problems)
        except LLMError as e:
            usage["fallback"] = str(e)
        log.warning("signal extraction for %s fell back to rules: %s", doc.filename, usage["fallback"])
    return notice_rules.extract_signal(doc, suppliers), usage
