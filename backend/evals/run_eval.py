"""Run the evaluation over the 8 sample scenarios and print the metrics.

    python evals/run_eval.py                       # in-process: starts the app and the mock ERP itself
    python evals/run_eval.py --base-url http://localhost:8000 --erp-url http://localhost:8100   # live server
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# The evaluation may wait for a per-minute rate limit to reset; the live app should not keep a user waiting that long.
os.environ.setdefault("LLM_RETRY_MAX_WAIT_S", "65")
os.environ.setdefault("LLM_MAX_ATTEMPTS", "6")

from evals.runner import print_results, run_all, run_isolated  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", help="evaluate a running SupplyGuard server instead of an in-process app")
    ap.add_argument("--erp-url", help="mock ERP URL (for fault injection) when using --base-url")
    ap.add_argument("--repeats", type=int, default=3, help="runs per scenario (more runs = steadier p95)")
    a = ap.parse_args()
    if a.base_url:
        result = asyncio.run(run_all(base_url=a.base_url, erp_url=a.erp_url, repeats=a.repeats, save=True))
    else:
        result = asyncio.run(run_isolated(a.repeats))
    print_results(result)


if __name__ == "__main__":
    main()
