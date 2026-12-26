"""SupplyGuard API: autonomous supply-chain & SLA disruption resolver.

    uvicorn app.main:app --port 8000          (from the backend folder)
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.adapters.erp_client import ERPClient
from app.adapters.llm import make_client
from app.adapters.store import Store
from app.config import settings
from app.orchestration.workflow import Services
from app.routers import incidents, misc
from app.services.contracts import ContractLibrary

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def create_app(erp_transport=None, llm_transport=None, db_path=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = Store(db_path or settings.db_path)
        await store.open()
        library = ContractLibrary(settings.contracts_dir).load()
        erp = ERPClient(transport=erp_transport)
        llm = make_client(llm_transport)
        app.state.services = Services(store=store, library=library, erp=erp, llm=llm)
        try:
            yield
        finally:
            await erp.close()
            await llm.close()
            await store.close()

    app = FastAPI(title="SupplyGuard", version="1.0.0", lifespan=lifespan,
                  description="Reads disruption notices, finds affected POs, cites contract penalty clauses, "
                              "computes exposure with Decimal maths, picks backup suppliers and pauses for "
                              "human approval when the stakes or the doubt are high.")
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"],
                       allow_headers=["*"])
    app.include_router(incidents.router)
    app.include_router(misc.router)

    dist = settings.frontend_dist
    if dist.exists() and (dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/", include_in_schema=False)
        async def index():
            return FileResponse(dist / "index.html")

    return app


app = create_app()
