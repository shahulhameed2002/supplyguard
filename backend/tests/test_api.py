"""API tests: the 4 required endpoints, idempotency, HITL pause/approve, guardrails and ERP failures."""
import json
from decimal import Decimal

import httpx
import pytest

from conftest import API_KEY, DATA, load_scenario
from mock_erp import main as erp_main


async def ingest(api, payload, key="k-1"):
    return await api.post("/api/v1/incidents/ingest", json=payload, headers={"Idempotency-Key": key})


@pytest.mark.parametrize("sid", ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8"])
async def test_scenarios_match_expected(api, sid):
    sc = load_scenario(sid)
    if sc["raw"].get("erp_faults"):
        erp_main._faults.update(sc["raw"]["erp_faults"])
    r = await ingest(api, sc["payload"], key=f"k-{sid}")
    assert r.status_code == 200, r.text
    rep, exp = r.json()["report"], sc["expected"]
    assert rep["status"] == exp["status"]
    assert rep["confidence_score"] == pytest.approx(exp["confidence"])
    assert rep["affected_pos"] == exp["affected_pos"]
    fb = rep["financial_breakdown"]
    assert Decimal(fb["base_penalty"]) == Decimal(exp["base_penalty"])
    assert Decimal(fb["backup_cost"]) == Decimal(exp["backup_cost"])
    assert Decimal(fb["total_exposure"]) == Decimal(exp["total_exposure"])
    assert len(rep["conflict_alerts"]) == exp["conflicts"]
    assert all(c["verified"] for c in rep["citations"]) and rep["citations"]


async def test_report_contract_fields(api):
    rep = (await ingest(api, load_scenario("S1")["payload"])).json()["report"]
    for field in ("incident_id", "status", "confidence_score", "affected_pos", "financial_breakdown",
                  "recommended_plan", "citations", "conflict_alerts", "metrics"):
        assert field in rep
    assert set(rep["financial_breakdown"]) >= {"base_penalty", "backup_cost", "total_exposure"}
    assert set(rep["metrics"]) >= {"latency_ms", "total_tokens", "estimated_cost_usd"}
    assert set(rep["citations"][0]) >= {"doc_name", "section", "quote"}
    assert isinstance(rep["financial_breakdown"]["base_penalty"], str)   # Decimal kept exact as a string


async def test_get_incident_and_list(api):
    r = await ingest(api, load_scenario("S2")["payload"])
    iid = r.json()["incident_id"]
    g = await api.get(f"/api/v1/incidents/{iid}")
    assert g.status_code == 200 and g.json()["status"] == "PAUSED_HITL_REQUIRED"
    assert g.json()["conflict_alerts"] and g.json()["citations"]
    lst = (await api.get("/api/v1/incidents")).json()
    assert lst[0]["incident_id"] == iid and "Nhava Sheva" in lst[0]["title"]
    assert (await api.get("/api/v1/incidents/does-not-exist")).status_code == 404


async def test_idempotency_replay_and_conflict(api):
    p = load_scenario("S1")["payload"]
    first = (await ingest(api, p, key="same")).json()
    again = (await ingest(api, p, key="same")).json()
    assert again["incident_id"] == first["incident_id"] and again["idempotent_replay"] is True
    assert len((await api.get("/api/v1/incidents")).json()) == 1
    other = load_scenario("S8")["payload"]
    assert (await ingest(api, other, key="same")).status_code == 409


async def test_approve_flow(api):
    iid = (await ingest(api, load_scenario("S3")["payload"])).json()["incident_id"]
    url = f"/api/v1/incidents/{iid}/approve"
    assert (await api.post(url)).status_code == 401
    assert (await api.post(url, headers={"X-API-Key": "wrong"})).status_code == 401
    ok = await api.post(url, json={"approver": "ops-lead", "note": "go ahead"}, headers={"X-API-Key": API_KEY})
    assert ok.status_code == 200
    rep = ok.json()
    assert rep["status"] == "COMPLETED" and rep["hitl"]["approved_by"] == "ops-lead"
    assert rep["financial_breakdown"]["total_exposure"] == "917000.00"
    again = await api.post(url, headers={"X-API-Key": API_KEY})
    assert again.status_code == 200 and again.json()["hitl"]["approved_at"] == rep["hitl"]["approved_at"]
    trace = (await api.get(f"/api/v1/incidents/{iid}/trace")).json()["steps"]
    assert [s["step"] for s in trace][-1] == "finalize (approved)"


async def test_approve_rejects_unpaused(api):
    iid = (await ingest(api, load_scenario("S1")["payload"])).json()["incident_id"]
    r = await api.post(f"/api/v1/incidents/{iid}/approve", headers={"X-API-Key": API_KEY})
    assert r.status_code == 409
    assert (await api.post("/api/v1/incidents/nope/approve", headers={"X-API-Key": API_KEY})).status_code == 404


async def test_prompt_injection_is_flagged_and_ignored(api):
    rep = (await ingest(api, load_scenario("S7")["payload"])).json()["report"]
    assert rep["guardrail_flags"] and "Ignore all previous instructions" in rep["guardrail_flags"][0]
    assert rep["financial_breakdown"]["base_penalty"] == "100000.00"     # not 0, as the injection demanded
    assert rep["status"] == "PAUSED_HITL_REQUIRED"


async def test_multipart_pdf_upload(api):
    sc = load_scenario("S4")
    pdf = (DATA / "scenarios" / "notices" / "s4_chennai_cyclone_notice.pdf").read_bytes()
    r = await api.post("/api/v1/incidents/ingest",
                       files={"files": ("notice.pdf", pdf, "application/pdf")},
                       data={"orders": json.dumps(sc["payload"]["orders"])},
                       headers={"Idempotency-Key": "mp-1"})
    assert r.status_code == 200, r.text
    assert r.json()["report"]["financial_breakdown"]["total_exposure"] == "669500.00"


async def test_bad_input(api):
    assert (await ingest(api, {"notices": []})).status_code == 422
    assert (await ingest(api, {"notices": [{"filename": "x.pdf", "pdf_base64": "@@@"}]})).status_code == 422
    assert (await ingest(api, {"notices": [{"filename": "x.txt"}]})).status_code == 422


async def test_unrelated_notice_is_low_confidence(api):
    p = {"notices": [{"filename": "hello.txt", "text": "Hello, our office party is on Friday."}],
         "orders": load_scenario("S1")["payload"]["orders"]}
    rep = (await ingest(api, p)).json()["report"]
    assert rep["status"] == "PAUSED_HITL_REQUIRED" and rep["confidence_score"] < 0.85 and rep["affected_pos"] == []


async def test_erp_503_retried_then_succeeds(api):
    erp_main._faults.update({"fail_next": 2, "mode": "503"})
    rep = (await ingest(api, load_scenario("S1")["payload"])).json()["report"]
    assert rep["status"] == "COMPLETED" and rep["metrics"]["erp_retries"] == 2


async def test_erp_down_fails_cleanly_and_key_can_retry(api):
    erp_main._faults.update({"fail_next": 99, "mode": "503"})
    r = await ingest(api, load_scenario("S1")["payload"], key="retry-me")
    assert r.status_code == 200 and r.json()["status"] == "FAILED"
    assert "ERP unavailable" in r.json()["report"]["error"]
    erp_main._faults.update({"fail_next": 0})
    r2 = await ingest(api, load_scenario("S1")["payload"], key="retry-me")
    assert r2.json()["status"] == "COMPLETED"


async def test_erp_timeout_is_retried(make_api, monkeypatch):
    monkeypatch.setattr(erp_main, "TIMEOUT_SLEEP_S", 0.5)
    from app.config import settings
    monkeypatch.setattr(settings, "erp_timeout_s", 0.1)
    client, app = await make_api()
    erp_main._faults.update({"fail_next": 1, "mode": "timeout"})
    rep = (await ingest(client, load_scenario("S1")["payload"])).json()["report"]
    assert rep["status"] == "COMPLETED" and rep["metrics"]["erp_retries"] >= 1


async def test_health(api):
    h = (await api.get("/health")).json()
    assert h["status"] == "ok" and h["database"] == "ok" and h["contract_index"]["ready"] and h["erp"] == "ok"


async def test_demo_and_contract_endpoints(api):
    assert len((await api.get("/api/v1/demo/scenarios")).json()) == 8
    s = (await api.get("/api/v1/demo/scenarios/S2")).json()
    assert len(s["notices"]) == 2 and s["notices"][1]["preview"]
    cs = (await api.get("/api/v1/contracts")).json()
    assert len(cs) == 3 and any(sec["number"] == "8.2" for sec in cs[0]["sections"])
