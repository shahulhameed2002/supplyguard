"""Settings, read from environment variables (and an optional backend/.env file)."""
from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Tiny .env reader (KEY=VALUE lines). Real environment variables always win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(BASE_DIR / ".env")


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


class Settings:
    def __init__(self) -> None:
        self.data_dir = Path(_env("DATA_DIR", str(BASE_DIR / "data")))
        self.contracts_dir = self.data_dir / "contracts"
        self.scenarios_dir = self.data_dir / "scenarios"
        self.db_path = Path(_env("DB_PATH", str(BASE_DIR / "supplyguard.db")))
        self.frontend_dist = Path(_env("FRONTEND_DIST", str(BASE_DIR.parent / "frontend" / "dist")))

        # Security
        self.api_key = _env("API_KEY", "change-me-demo-key")
        self.cors_origins = [o for o in _env("CORS_ORIGINS", "http://localhost:5173").split(",") if o]

        # Business rules (brief: pause above INR 8,50,000 / USD 10,000, or below 0.85 confidence)
        self.hitl_exposure_inr = Decimal(_env("HITL_EXPOSURE_INR", "850000"))
        self.hitl_min_confidence = float(_env("HITL_MIN_CONFIDENCE", "0.85"))
        self.fx_to_inr = {"INR": Decimal("1"), "USD": Decimal(_env("FX_USD_INR", "85"))}

        # Mock ERP
        self.erp_base_url = _env("ERP_BASE_URL", "http://localhost:8100")
        self.erp_timeout_s = float(_env("ERP_TIMEOUT_S", "2.0"))
        self.erp_max_attempts = int(_env("ERP_MAX_ATTEMPTS", "3"))

        # LLM: "rules" (no LLM, deterministic parser) | "openai" (any OpenAI-compatible API) | "gemini" | "ollama"
        self.llm_provider = _env("LLM_PROVIDER", "rules").lower()
        self.llm_model = _env("LLM_MODEL", "")
        self.llm_api_key = _env("LLM_API_KEY", "")
        self.llm_base_url = _env("LLM_BASE_URL", "https://api.openai.com/v1")
        self.ollama_url = _env("OLLAMA_URL", "http://localhost:11434")
        self.llm_timeout_s = float(_env("LLM_TIMEOUT_S", "30"))
        self.llm_max_attempts = int(_env("LLM_MAX_ATTEMPTS", "4"))
        self.llm_retry_max_wait_s = float(_env("LLM_RETRY_MAX_WAIT_S", "10"))
        # Prices in USD per 1 million tokens, used only for the estimated_cost_usd metric. Set them for your model.
        self.llm_price_in_per_m = Decimal(_env("LLM_PRICE_INPUT_PER_M", "0"))
        self.llm_price_out_per_m = Decimal(_env("LLM_PRICE_OUTPUT_PER_M", "0"))


settings = Settings()
