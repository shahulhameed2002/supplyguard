"""Step: ground the contract (LLM call 2). Find the penalty and force-majeure terms with verbatim citations."""
from __future__ import annotations

import logging
import re
from decimal import Decimal
from typing import Optional

from app.adapters.llm import LLMClient, LLMError
from app.schemas import Citation, ContractTerms
from app.services.contracts import Contract, Section
from app.services.guardrails import wrap_untrusted
from app.services.prompts import CLAUSE_SCHEMA, CLAUSE_SYSTEM
from app.services.quotes import quote_in, split_sentences, value_in_quote

log = logging.getLogger("supplyguard.clauses")

CUR = r"(INR|USD|Rs\.?|₹|\$)"
RATE_FIXED = re.compile(CUR + r"\s?([\d,]+(?:\.\d+)?)\s*(?:\([^)]*\)\s*)?(?:for each|per)\s+(?:calendar\s+)?day",
                        re.IGNORECASE)
RATE_PCT = re.compile(r"\(?([\d.]+)\s?%\)?\s+of the (?:total )?(?:value of the affected Purchase Order|"
                      r"purchase order value|PO value)\s+(?:for each|per)\s+(?:calendar\s+)?day", re.IGNORECASE)
GRACE = re.compile(r"grace period of\s+(?:[a-z\-]+\s+)?\(?(\d+)\)?\s+(?:calendar\s+|business\s+)?days?",
                   re.IGNORECASE)
CAP_PCT = re.compile(r"(?:shall not exceed|capped at)\s+(?:[a-z\- ]+?\s+)?\(?([\d.]+)\s?%\)?\s+of the", re.IGNORECASE)
CAP_FIXED = re.compile(r"(?:shall not exceed|capped at)\s+" + CUR + r"\s?([\d,]+(?:\.\d+)?)", re.IGNORECASE)
FM_COVER = re.compile(r"force majeure event\W{0,3}\s*means|force majeure (?:includes|shall include)", re.IGNORECASE)
FM_EXCL = re.compile(r"(?:shall|does) not include|excludes?|shall not constitute", re.IGNORECASE)
FM_EFFECT = re.compile(r"no liquidated damages shall be payable|shall not be liable", re.IGNORECASE)

QUERIES = {
    "rate": "late delivery liquidated damages penalty per calendar day of delay grace period",
    "cap": "cap on liquidated damages shall not exceed value of the purchase order",
    "fm": "force majeure event means including exclusions shall not include effect no liquidated damages payable",
}


def _cur(s: Optional[str]) -> Optional[str]:
    if not s:
        return None
    s = s.upper().replace("RS.", "INR").replace("RS", "INR").replace("₹", "INR").replace("$", "USD")
    return s


def _cite(c: Contract, sec: Section, quote: str, supports: str) -> Citation:
    return Citation(doc_name=c.doc_name, section=sec.number, quote=quote, contract_id=c.contract_id,
                    supports=supports, page=sec.page, verified=quote_in(quote, sec.text))


def _ordered_sections(c: Contract, query: str) -> list[Section]:
    """Search results first (best match), then every other section as a safety net."""
    hits = [s for s, _ in c.search(query, k=len(c.sections))]
    return hits + [s for s in c.sections if s not in hits]


def _first(c: Contract, query: str, rx: re.Pattern) -> Optional[tuple[Section, str, re.Match]]:
    for sec in _ordered_sections(c, query):
        for sent in split_sentences(sec.text):
            m = rx.search(sent)
            if m:
                return sec, sent, m
    return None


def rules_terms(c: Contract) -> tuple[Optional[ContractTerms], list[str]]:
    problems: list[str] = []
    cites: list[Citation] = []
    rate_type = rate_value = rate_currency = None
    if (hit := _first(c, QUERIES["rate"], RATE_PCT)):
        sec, sent, m = hit
        rate_type, rate_value = "percent_of_po_value_per_day", Decimal(m.group(1))
        cites.append(_cite(c, sec, sent, "rate"))
    elif (hit := _first(c, QUERIES["rate"], RATE_FIXED)):
        sec, sent, m = hit
        rate_type, rate_value, rate_currency = "fixed_per_day", Decimal(m.group(2).replace(",", "")), _cur(m.group(1))
        cites.append(_cite(c, sec, sent, "rate"))
    else:
        problems.append("no late-delivery penalty rate found")

    grace = 0
    if (hit := _first(c, QUERIES["rate"], GRACE)):
        sec, sent, m = hit
        grace = int(m.group(1))
        cites.append(_cite(c, sec, sent, "grace"))
    else:
        problems.append("no grace period found (assumed 0 days)")

    cap_type, cap_value, cap_currency = "none", None, None
    if (hit := _first(c, QUERIES["cap"], CAP_PCT)):
        sec, sent, m = hit
        cap_type, cap_value = "percent_of_po_value", Decimal(m.group(1))
        cites.append(_cite(c, sec, sent, "cap"))
    elif (hit := _first(c, QUERIES["cap"], CAP_FIXED)):
        sec, sent, m = hit
        cap_type, cap_value, cap_currency = "fixed_amount", Decimal(m.group(2).replace(",", "")), _cur(m.group(1))
        cites.append(_cite(c, sec, sent, "cap"))

    covered = excluded = ""
    if (hit := _first(c, QUERIES["fm"], FM_COVER)):
        sec, sent, _ = hit
        covered = sent
        cites.append(_cite(c, sec, sent, "force_majeure_events"))
    else:
        problems.append("no force-majeure definition found")
    fm_secs = [s for s in c.sections if "force majeure" in (s.title + " " + s.text).lower()]
    for sec in fm_secs:
        for sent in split_sentences(sec.text):
            if FM_EXCL.search(sent) and "force majeure" in sent.lower() and not excluded:
                excluded = sent
                cites.append(_cite(c, sec, sent, "force_majeure_exclusions"))
            elif FM_EFFECT.search(sent) and not any(x.supports == "force_majeure_effect" for x in cites):
                cites.append(_cite(c, sec, sent, "force_majeure_effect"))

    if rate_type is None:
        return None, problems
    return ContractTerms(contract_id=c.contract_id, doc_name=c.doc_name, rate_type=rate_type, rate_value=rate_value,
                         rate_currency=rate_currency, grace_days=grace, cap_type=cap_type, cap_value=cap_value,
                         cap_currency=cap_currency, fm_covered_text=covered, fm_excluded_text=excluded,
                         citations=cites), problems


def _llm_context(c: Contract) -> str:
    picked: list[Section] = []
    for q in QUERIES.values():
        for s, _ in c.search(q, k=3):
            if s not in picked:
                picked.append(s)
    blocks = "\n\n".join(f"[Section {s.number} {s.title}]\n{s.text}" for s in picked)
    return wrap_untrusted(c.doc_name, blocks)


def verify_llm_terms(c: Contract, d: dict) -> tuple[Optional[ContractTerms], list[str]]:
    problems = []
    cites = []

    def check(prefix: str, value, supports: str, required: bool = True):
        sec = c.section(str(d.get(f"{prefix}_section", "")).replace("Section", "").strip())
        quote = d.get(f"{prefix}_quote", "")
        if not quote:
            if required:
                problems.append(f"{prefix}: no quote")
            return
        if not sec or not quote_in(quote, sec.text):
            problems.append(f"{prefix}: quote not found in section {d.get(prefix + '_section')}")
            return
        if value is not None and not value_in_quote(value, quote):
            problems.append(f"{prefix}: value {value} not in its quote")
            return
        cites.append(Citation(doc_name=c.doc_name, section=sec.number, quote=quote, contract_id=c.contract_id,
                              supports=supports, page=sec.page, verified=True))

    check("rate", d.get("rate_value"), "rate")
    check("grace", d.get("grace_days"), "grace")
    if d.get("cap_type") != "none":
        check("cap", d.get("cap_value"), "cap")
    check("fm_covered", None, "force_majeure_events")
    check("fm_excluded", None, "force_majeure_exclusions", required=False)
    if problems:
        return None, problems
    return ContractTerms(
        contract_id=c.contract_id, doc_name=c.doc_name, rate_type=d["rate_type"],
        rate_value=Decimal(str(d["rate_value"])), rate_currency=_cur(d.get("rate_currency")),
        grace_days=int(d["grace_days"]), cap_type=d["cap_type"],
        cap_value=Decimal(str(d["cap_value"])) if d.get("cap_value") is not None else None,
        cap_currency=_cur(d.get("cap_currency")), fm_covered_text=d.get("fm_covered_quote", ""),
        fm_excluded_text=d.get("fm_excluded_quote", ""), citations=cites), []


async def ground_contract(llm: LLMClient, c: Contract) -> tuple[Optional[ContractTerms], dict]:
    usage = {"tokens_in": 0, "tokens_out": 0, "calls": 0, "fallback": None, "problems": []}
    if llm.enabled:
        try:
            data, tin, tout = await llm.complete_json(
                CLAUSE_SYSTEM, f"Extract the late-delivery penalty terms.\n\n{_llm_context(c)}",
                CLAUSE_SCHEMA, "penalty_terms")
            usage.update(tokens_in=tin, tokens_out=tout, calls=1)
            terms, problems = verify_llm_terms(c, data)
            if terms:
                # keep the force-majeure "effect" citation from the rules pass for completeness
                rt, _ = rules_terms(c)
                if rt:
                    terms.citations += [x for x in rt.citations if x.supports == "force_majeure_effect"]
                return terms, usage
            usage["fallback"] = "; ".join(problems)
        except LLMError as e:
            usage["fallback"] = str(e)
        log.warning("clause extraction for %s fell back to rules: %s", c.contract_id, usage["fallback"])
    terms, problems = rules_terms(c)
    usage["problems"] = problems
    return terms, usage
