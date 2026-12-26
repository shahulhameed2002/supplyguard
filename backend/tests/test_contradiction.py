"""One notice that states two different delays must never be completed without a person."""
import httpx
import pytest

from conftest import load_scenario
from test_llm_path import LLM_SETTINGS, S1_DELAY, FakeLLM, signal

HEAD = "From: dispatch@orion-bearings.example\nDate: 2026-03-01\n\n"
ONE = "All pending shipments from Orion Bearings will be delayed by 1 day."


async def ingest(api, text, key):
    body = {"notices": [{"filename": "letter.txt", "text": text}], "orders": load_scenario("S1")["payload"]["orders"]}
    r = await api.post("/api/v1/incidents/ingest", json=body, headers={"Idempotency-Key": key})
    return r.json()["report"]


@pytest.mark.parametrize("text", [f"{HEAD}{ONE}\n\n{S1_DELAY}", f"{HEAD}{S1_DELAY}\n\n{ONE}"])
async def test_two_delays_in_one_notice_pause_for_a_person(api, text):
    rep = await ingest(api, text, "two-delays")
    assert rep["status"] == "PAUSED_HITL_REQUIRED"
    assert rep["disruption"]["delay_days"] == 5 and rep["financial_breakdown"]["base_penalty"] == "25000.00"
    assert [s["value"] for s in rep["conflict_alerts"][0]["sources"]] == ["5 days", "1 days"]


async def test_same_delay_twice_is_not_a_conflict(api):
    rep = await ingest(api, f"{HEAD}{S1_DELAY}\n\nTo repeat: a delay of 5 days.", "same-delay")
    assert rep["status"] == "COMPLETED" and rep["conflict_alerts"] == []


async def test_llm_that_picks_the_smaller_delay_is_still_paused(make_api):
    fake = FakeLLM(signal(1, ONE))
    api, _ = await make_api(llm_transport=httpx.MockTransport(fake.handler), **LLM_SETTINGS)
    rep = await ingest(api, f"{HEAD}{ONE}\n\n{S1_DELAY}", "llm-small")
    assert rep["metrics"]["llm_fallbacks"] == 0
    assert rep["status"] == "PAUSED_HITL_REQUIRED" and len(rep["conflict_alerts"]) == 1
