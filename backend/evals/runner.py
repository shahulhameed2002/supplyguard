"""Evaluation: run every scenario in data/scenarios through the real API and score it.

Metrics
  Citation Accuracy      share of returned citations whose quote is verbatim in the cited contract section
                         AND whose section is one the scenario expects
  Extraction Match (F1)  field-level F1 over: event type, entity, delay days, start date, affected POs,
                         contract terms (rate, grace, cap) and per-PO late days and force-majeure decision
  p95 Latency            95th percentile of request time (each scenario runs `repeats` times)
  Average Cost           mean estimated_cost_usd per incident (0 when LLM_PROVIDER=rules)
Also reported: exact match of base penalty / total exposure / status / plan per scenario.
"""
from __future__ import annotations

import json
import math
import time
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Optional

import httpx

ROOT = Path(__file__).resolve().parent.parent
SCEN = ROOT / "data" / "scenarios"
RESULTS = Path(__file__).resolve().parent / "results.json"


def p95(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]   # nearest-rank method


def _norm_num(x) -> str:
    return str(Decimal(str(x)).normalize()) if x is not None else ""


def score_fields(exp: dict, rep: dict) -> tuple[int, int, int, list[str]]:
    """Return (tp, fp, fn, mismatches)."""
    tp = fp = fn = 0
    miss: list[str] = []

    def cmp(name, e, p):
        nonlocal tp, fp, fn
        if p is None or p == "":
            fn += 1
            miss.append(f"{name}: expected {e}, got nothing")
        elif str(e).lower() == str(p).lower():
            tp += 1
        else:
            fp += 1
            fn += 1
            miss.append(f"{name}: expected {e}, got {p}")

    d = rep.get("disruption") or {}
    cmp("event_type", exp["event_type"], d.get("event_type"))
    cmp("entity", exp["entity"], d.get("entity"))
    cmp("delay_days", exp["delay_days"], d.get("delay_days"))
    cmp("start_date", exp["start_date"], d.get("start_date"))

    got_pos, exp_pos = set(rep.get("affected_pos") or []), set(exp["affected_pos"])
    tp += len(got_pos & exp_pos)
    fn += len(exp_pos - got_pos)
    fp += len(got_pos - exp_pos)
    miss += [f"affected PO missing: {p}" for p in exp_pos - got_pos] + [f"extra PO: {p}" for p in got_pos - exp_pos]

    terms = {t["contract_id"]: t for t in rep.get("contract_terms") or []}
    for cid, et in exp["contracts"].items():
        t = terms.get(cid, {})
        cmp(f"{cid}.rate", _norm_num(et["rate_value"]), _norm_num(t.get("rate_value")) if t else None)
        cmp(f"{cid}.grace", et["grace_days"], t.get("grace_days") if t else None)
        cmp(f"{cid}.cap", _norm_num(et["cap_value"]), _norm_num(t.get("cap_value")) if t else None)

    rows = {r["po_id"]: r for r in ((rep.get("financial_breakdown") or {}).get("per_po") or [])}
    for po, e in exp["per_po"].items():
        r = rows.get(po, {})
        cmp(f"{po}.late_days", e["late_days"], r.get("late_days") if r else None)
        cmp(f"{po}.force_majeure", e["force_majeure"], r.get("force_majeure") if r else None)
    return tp, fp, fn, miss


def score_citations(exp: dict, rep: dict, sections: dict) -> tuple[int, int]:
    """sections: {(contract_id, number): text}. Returns (correct, total)."""
    from app.services.quotes import quote_in
    correct = total = 0
    for c in rep.get("citations") or []:
        total += 1
        allowed = exp["citation_sections"].get(c.get("contract_id"), [])
        text = sections.get((c.get("contract_id"), c.get("section")), "")
        if c.get("section") in allowed and quote_in(c.get("quote", ""), text):
            correct += 1
    return correct, total


def plan_matches(exp: dict, rep: dict) -> bool:
    got: dict[str, list] = {}
    for a in ((rep.get("recommended_plan") or {}).get("allocations") or []):
        got.setdefault(a["po_id"], []).append([a["vendor_id"], a["quantity"]])
    want = {k: sorted(v) for k, v in exp["plan"].items()}
    return {k: sorted(v) for k, v in got.items()} == want


async def run_all(app=None, base_url: Optional[str] = None, erp_url: Optional[str] = None, repeats: int = 3,
                  save: bool = True, api_key: Optional[str] = None) -> dict:
    from app.config import settings
    if base_url:
        client = httpx.AsyncClient(base_url=base_url, timeout=120)
        erp_admin = httpx.AsyncClient(base_url=erp_url or settings.erp_base_url, timeout=10)
        contracts = (await client.get("/api/v1/contracts")).json()
    else:
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://eval", timeout=120)
        erp_admin = app.state.services.erp._client
        lib = app.state.services.library
        contracts = [{"contract_id": c.contract_id,
                      "sections": [{"number": s.number, "text": s.text} for s in c.sections]}
                     for c in lib.contracts.values()]
    sections = {(c["contract_id"], s["number"]): s["text"] for c in contracts for s in c["sections"]}

    latencies, costs, rows = [], [], []
    llm_steps = llm_fallbacks = 0
    tp = fp = fn = cit_ok = cit_total = 0
    try:
        for path in sorted(SCEN.glob("S*.json")):
            sc = json.loads(path.read_text())
            body = (await client.get(f"/api/v1/demo/scenarios/{sc['id']}")).json()
            payload = {"notices": [{k: v for k, v in n.items() if k != "preview"} for n in body["notices"]],
                       "orders": body["orders"]}
            exp = sc["expected"]
            report = None
            for i in range(repeats):
                if sc.get("erp_faults") and i == 0:
                    await erp_admin.post("/admin/faults", json=sc["erp_faults"])
                t0 = time.perf_counter()
                r = await client.post("/api/v1/incidents/ingest", json=payload,
                                      headers={"Idempotency-Key": f"eval-{sc['id']}-{i}-{uuid.uuid4()}"})
                latencies.append(time.perf_counter() - t0)
                r.raise_for_status()
                rep = r.json()["report"]
                costs.append(rep["metrics"]["estimated_cost_usd"])
                llm_steps += rep["metrics"].get("llm_steps", 0)
                llm_fallbacks += rep["metrics"].get("llm_fallbacks", 0)
                if i == 0:
                    report = rep
            a, b, c, miss = score_fields(exp, report)
            tp, fp, fn = tp + a, fp + b, fn + c
            ok, tot = score_citations(exp, report, sections)
            cit_ok, cit_total = cit_ok + ok, cit_total + tot
            fb = report.get("financial_breakdown") or {}
            rows.append({
                "id": sc["id"], "title": sc["title"],
                "status": report["status"], "status_ok": report["status"] == exp["status"],
                "confidence": report["confidence_score"],
                "confidence_ok": abs(report["confidence_score"] - exp["confidence"]) < 1e-9,
                "base_penalty": fb.get("base_penalty"), "expected_base_penalty": exp["base_penalty"],
                "penalty_ok": Decimal(str(fb.get("base_penalty", "-1"))) == Decimal(exp["base_penalty"]),
                "total_exposure": fb.get("total_exposure"), "expected_total_exposure": exp["total_exposure"],
                "exposure_ok": Decimal(str(fb.get("total_exposure", "-1"))) == Decimal(exp["total_exposure"]),
                "plan_ok": plan_matches(exp, report),
                "conflicts": len(report.get("conflict_alerts") or []),
                "conflicts_ok": len(report.get("conflict_alerts") or []) == exp["conflicts"],
                "citations_correct": ok, "citations_total": tot,
                "erp_retries": report["metrics"].get("erp_retries", 0),
                "mismatches": miss})
    finally:
        if base_url:
            await client.aclose()
            await erp_admin.aclose()
        else:
            await client.aclose()

    f1 = (2 * tp / (2 * tp + fp + fn)) if (tp + fp + fn) else 0.0
    result = {
        "citation_accuracy": round(cit_ok / cit_total, 4) if cit_total else 0.0,
        "extraction_f1": round(f1, 4),
        "p95_latency_s": round(p95(latencies), 3),
        "avg_cost_usd": round(sum(costs) / len(costs), 6) if costs else 0.0,
        "penalty_exact_match": f"{sum(r['penalty_ok'] for r in rows)}/{len(rows)}",
        "exposure_exact_match": f"{sum(r['exposure_ok'] for r in rows)}/{len(rows)}",
        "status_match": f"{sum(r['status_ok'] for r in rows)}/{len(rows)}",
        "plan_match": f"{sum(r['plan_ok'] for r in rows)}/{len(rows)}",
        "runs": len(latencies), "repeats": repeats,
        "llm_provider": settings.llm_provider,
        "llm_steps": llm_steps, "llm_fallbacks": llm_fallbacks,
        "scenarios": rows,
        "ran_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if save:
        RESULTS.write_text(json.dumps(result, indent=2, default=str))
    return result


async def run_isolated(repeats: int = 3, save: bool = True) -> dict:
    """Run the evaluation on a fresh in-process app (temporary database + the in-process mock ERP), so test
    incidents never appear in the live incident list."""
    import tempfile

    from app.main import create_app
    from mock_erp.main import app as erp_app

    with tempfile.TemporaryDirectory() as tmp:
        app = create_app(erp_transport=httpx.ASGITransport(app=erp_app), db_path=Path(tmp) / "eval.db")
        async with app.router.lifespan_context(app):
            return await run_all(app=app, repeats=repeats, save=save)


def print_results(r: dict) -> None:
    print("=" * 23 + " SUPPLYGUARD EVALUATION RESULTS " + "=" * 23)
    print(f"Citation Accuracy: {r['citation_accuracy'] * 100:.1f}%")
    print(f"Extraction Match (F1): {r['extraction_f1']:.2f}")
    print(f"p95 Latency: {r['p95_latency_s']:.2f}s")
    print(f"Average Cost per Incident: ${r['avg_cost_usd']:.4f}")
    print("-" * 78)
    print(f"Penalty exact match: {r['penalty_exact_match']}   Exposure exact match: {r['exposure_exact_match']}   "
          f"Status match: {r['status_match']}   Plan match: {r['plan_match']}")
    print(f"Runs: {r['runs']} ({r['repeats']} per scenario), LLM provider: {r['llm_provider']}")
    if r.get("llm_steps"):
        print(f"LLM answers used: {r['llm_steps'] - r['llm_fallbacks']}/{r['llm_steps']}   "
              f"(rules stepped in {r['llm_fallbacks']} times)")
    for s in r["scenarios"]:
        flag = "OK " if all(s[k] for k in ("status_ok", "penalty_ok", "exposure_ok", "plan_ok", "conflicts_ok")) \
            else "XX "
        print(f"  {flag}{s['id']} {s['status']:<21} conf {s['confidence']:.2f}  penalty {s['base_penalty']:>11}  "
              f"exposure {s['total_exposure']:>11}  cites {s['citations_correct']}/{s['citations_total']}  "
              f"{s['title']}")
        for m in s["mismatches"]:
            print(f"       - {m}")
