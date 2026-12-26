"""Async client for the (mock) ERP, with timeouts and retries on timeouts, connection errors and HTTP 5xx."""
from __future__ import annotations

import logging
from typing import Optional

import httpx
from tenacity import AsyncRetrying, RetryError, retry_if_exception, stop_after_attempt, wait_exponential

from app.config import settings
from app.schemas import PurchaseOrder, Vendor

log = logging.getLogger("supplyguard.erp")


class ERPUnavailable(Exception):
    pass


def _retryable(exc: BaseException) -> bool:
    if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError)):
        return True
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code >= 500


class ERPClient:
    def __init__(self, base_url: Optional[str] = None, transport: Optional[httpx.AsyncBaseTransport] = None,
                 timeout_s: Optional[float] = None, max_attempts: Optional[int] = None):
        self.base_url = base_url or settings.erp_base_url
        self.timeout_s = timeout_s or settings.erp_timeout_s
        self.max_attempts = max_attempts or settings.erp_max_attempts
        self._client = httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout_s, transport=transport)
        self.retries = 0   # counted per call to reset_counter()

    async def close(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: Optional[dict] = None) -> dict:
        attempt_no = 0
        try:
            async for attempt in AsyncRetrying(stop=stop_after_attempt(self.max_attempts),
                                               wait=wait_exponential(multiplier=0.2, max=2),
                                               retry=retry_if_exception(_retryable), reraise=False):
                with attempt:
                    attempt_no += 1
                    if attempt_no > 1:
                        self.retries += 1
                        log.warning("ERP retry %d for %s", attempt_no - 1, path)
                    r = await self._client.get(path, params=params)
                    r.raise_for_status()
                    return r.json()
        except RetryError as e:
            raise ERPUnavailable(f"ERP {path} failed after {self.max_attempts} attempts: "
                                 f"{e.last_attempt.exception()!r}") from e
        except httpx.HTTPStatusError as e:   # 4xx: not retried
            raise ERPUnavailable(f"ERP {path} returned {e.response.status_code}") from e
        raise ERPUnavailable(f"ERP {path}: no response")

    async def health(self) -> bool:
        try:
            r = await self._client.get("/health")
            return r.status_code == 200
        except Exception:
            return False

    async def purchase_orders(self) -> list[PurchaseOrder]:
        data = await self._get("/purchase-orders", {"status": "OPEN"})
        return [PurchaseOrder(**p) for p in data["purchase_orders"]]

    async def vendors(self, sku: str) -> list[Vendor]:
        data = await self._get("/vendors", {"sku": sku})
        return [Vendor(**v) for v in data["vendors"]]

    async def free_stock(self, warehouse_id: str, sku: str) -> int:
        data = await self._get("/inventory", {"warehouse_id": warehouse_id, "sku": sku})
        return sum(int(r["free_qty"]) for r in data["inventory"])
