import base64
import json
from pathlib import Path

import httpx
import pytest

from app.config import settings
from mock_erp import main as erp_main

DATA = Path(__file__).resolve().parent.parent / "data"
API_KEY = "test-key"


def load_scenario(sid: str) -> dict:
    s = json.loads((DATA / "scenarios" / f"{sid}.json").read_text())
    notices = []
    for name in s["notices"]:
        f = DATA / "scenarios" / "notices" / name
        if name.endswith(".pdf"):
            notices.append({"filename": name, "pdf_base64": base64.b64encode(f.read_bytes()).decode()})
        else:
            notices.append({"filename": name, "text": f.read_text()})
    return {"payload": {"notices": notices, "orders": s["orders"]}, "expected": s["expected"], "raw": s}


@pytest.fixture
async def make_api(tmp_path, monkeypatch):
    """Factory: start the app (mock ERP in-process, temp database) and return (client, app)."""
    opened = []

    async def _make(llm_transport=None, erp_transport=None, **overrides):
        monkeypatch.setattr(settings, "api_key", API_KEY)
        monkeypatch.setattr(settings, "llm_provider", "rules")   # tests never call a real LLM, whatever .env says
        for k, v in overrides.items():
            monkeypatch.setattr(settings, k, v)
        erp_main._faults.update({"fail_next": 0, "mode": "503"})
        from app.main import create_app
        app = create_app(erp_transport=erp_transport or httpx.ASGITransport(app=erp_main.app),
                         llm_transport=llm_transport, db_path=tmp_path / f"test{len(opened)}.db")
        ctx = app.router.lifespan_context(app)
        await ctx.__aenter__()
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", timeout=60)
        opened.append((client, ctx))
        return client, app

    yield _make
    for client, ctx in opened:
        await client.aclose()
        await ctx.__aexit__(None, None, None)
    erp_main._faults.update({"fail_next": 0, "mode": "503"})


@pytest.fixture
async def api(make_api):
    client, _ = await make_api()
    return client
