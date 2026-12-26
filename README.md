# SupplyGuard: Autonomous Supply Chain & SLA Disruption Resolver

SupplyGuard reads a supply disruption notice (PDF, email or text), finds the purchase orders it makes late, cites
the exact penalty clauses from the customer contracts, calculates the money at risk with deterministic `Decimal`
maths, picks the cheapest on-time backup supplier (splitting between two vendors when needed), and **pauses for
human approval** when the exposure is above ₹8,50,000 ($10,000) or confidence is below 0.85.

**The core idea:** the AI reads, Python counts. A language model (optional) may only pull facts out of documents,
and every fact must come with a word-for-word quote that the system checks. All arithmetic, all business rules and
the pause decision are plain, unit-tested Python.

### At a glance

- **Problem:** one late shipment can trigger contract penalties, and working them out by hand is slow and error-prone.
- **What it does:** notice in → late orders, cited penalty clause, exact penalty and backup supplier out.
- **Safety:** quotes are checked word for word, hidden instructions in PDFs are flagged, and risky cases wait for a human.
- **Checked by:** 71 automated tests and 8 end-to-end scenarios (rule-based mode, synthetic data; see [limits](#9-limits-and-honest-notes)).

<!-- After adding pictures to docs/, remove this comment line and the closing one below.
![Incident result](docs/incident.png)
![Human approval](docs/approval.png)
-->

| | |
|---|---|
| Backend | Python 3.10+, FastAPI (async), Pydantic v2, SQLite (`aiosqlite`), `httpx` + `tenacity` |
| Frontend | React 18 + Vite (served by the backend after `npm run build`) |
| Documents | `pdfplumber` (PDF → text, per page), BM25 search over numbered contract sections |
| AI | Rule-based parser by default (no key needed); optional LLM: any OpenAI-compatible API, Gemini, or local Ollama |
| Tests | 71 pytest tests + an 8-scenario evaluation harness |

> **Data note:** the organisers' starter kit was not available while building, so `backend/data/` holds
> **synthetic** stand-ins of the same shape (3 MSA PDFs, mock ERP JSON, 8 scenarios with expected answers).
> Every synthetic file says so. See [backend/data/DATA_NOTE.md](backend/data/DATA_NOTE.md) for how to swap in the
> real kit.

---

## 1. Quick start

```bash
git clone https://github.com/shahulhameed2002/supplyguard.git
cd supplyguard
```

### Option A: Docker (one command)

> The Docker build has not been tested yet. Option B is the tested way to run the project.

```bash
docker-compose up --build
```

Open **http://localhost:8000** (UI) and **http://localhost:8000/docs** (API). The mock ERP runs on :8100.
The approve key is `change-me-demo-key` unless you set `API_KEY` (e.g. `API_KEY=my-secret docker-compose up --build`).

### Option B: local, one script

```bash
./run_local.sh          # macOS / Linux / Git Bash
.\run_local.ps1         # Windows PowerShell
```

It creates a virtual environment, installs the requirements, builds the frontend, starts the mock ERP (:8100)
and the app (:8000). Needs Python 3.10+ and Node 18+.

### Option C: manual (for development)

```bash
# terminal 1: mock ERP
cd backend
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env                                      # then edit API_KEY
uvicorn mock_erp.main:app --port 8100

# terminal 2: API
cd backend && source .venv/bin/activate
uvicorn app.main:app --port 8000 --reload

# terminal 3: frontend with hot reload (proxies /api to :8000)
cd frontend && npm install && npm run dev                 # http://localhost:5173
```

### Run the tests and the evaluation

```bash
cd backend
python -m pytest -q                 # 71 tests
python evals/run_eval.py            # the 8 scenarios, in-process (no server needed)
python evals/run_eval.py --base-url http://localhost:8000 --erp-url http://localhost:8100   # against a live server
```

The UI's **Evaluation** page runs the same harness on an isolated test database.

---

## 2. Architecture

```mermaid
flowchart TB
  UI[React UI / any client] -->|POST /ingest + Idempotency-Key| API[FastAPI routers]
  API --> WF
  subgraph WF[Orchestration: async state machine, state saved to SQLite after every step]
    direction LR
    P[1 Parse PDF/text + injection scan] --> E[2 Extract signals<br/>LLM or rules, quotes verified]
    E --> C[3 Resolve conflicts<br/>authority + recency]
    C --> M[4 Match affected POs]
    M --> G[5 Ground contracts<br/>BM25 + LLM or rules, quotes verified]
    G --> D[6 Decimal penalty]
    D --> B[7 Backup supplier<br/>cheapest on time, 2-vendor split]
    B --> H{8 Gate<br/>exposure > ₹8.5L<br/>or confidence < 0.85?}
  end
  H -->|no| OK[COMPLETED + MitigationReport]
  H -->|yes| PAUSE[PAUSED_HITL_REQUIRED]
  PAUSE -->|POST /approve + X-API-Key<br/>loads saved state, runs only finalize| OK
  WF -.-> DB[(SQLite: incidents,<br/>checkpoints, idempotency keys)]
  WF -.-> ERP[Mock ERP<br/>timeouts + retries on 503]
  WF -.-> LIB[Contract library<br/>numbered sections + BM25]
  WF -.-> LLM[LLM adapter<br/>JSON schema, token count]
```

Only steps 2 and 5 may call an LLM. Steps 3, 4, 6, 7 and 8 are deterministic Python rules.

### How one incident flows

1. **Ingest.** The client sends notices (JSON with `text` / `pdf_base64`, or multipart file upload) and the open
   orders. The `Idempotency-Key` is reserved first: the same key with the same body returns the saved result;
   the same key with a different body returns **409**. A failed run may be retried with the same key.
2. **Parse.** PDFs become text page by page. Every document is scanned for instruction-like text (prompt
   injection); hits are flagged and lower confidence.
3. **Extract signals.** For each notice: source type (official authority / supplier official / email /
   informal), issue date, event type (supplier delay / port closure / port congestion), causes (cyclone,
   government order…), the affected port or supplier, the delay in days, the start date, **each with the exact
   sentence it came from**.
4. **Resolve conflicts.** The most authoritative source wins (official authority > supplier official > email >
   informal), then the newest. Any disagreement about the same port or supplier becomes a `conflict_alert` that
   lists every source, its value, its quote and the rule applied, and confidence drops.
   One notice that states two different delays also raises an alert and always pauses for a person. In rule-based
   mode the worst case is shown.
5. **Match POs.** A port closure holds cargo until the port reopens; any other delay moves the ETA by the delay.
   A PO is affected when its new delivery date is after its due date.
6. **Ground the contract.** For each affected PO's MSA, BM25 finds the penalty, cap and force-majeure sections.
   The extractor returns rate, grace period, cap and the force-majeure definition/exclusions, each with section
   number and verbatim quote. A quote that is not found word for word in that section is rejected.
7. **Calculate.** `penalty = 0 if force majeure else min(cap, max(0, late − grace) × daily_rate)` with `Decimal`,
   rounded once, half-up, to 2 decimals. USD converts to INR at a fixed rate (`FX_USD_INR`).
8. **Backup plan.** Own warehouse stock first. Then the cheapest vendor (price × qty + freight) that can deliver
   by the due date; a **2-vendor split** only when no single vendor has enough stock. Stock used for one PO is not
   offered again for the next. ERP calls time out and retry up to 3 times on timeouts / 5xx with back-off; if the
   ERP stays down the incident ends as `FAILED` with a clear reason (it never crashes).
9. **Gate.** Pause if total exposure > `HITL_EXPOSURE_INR` or confidence < `HITL_MIN_CONFIDENCE`.
10. **Approve and resume.** `POST /approve` (with `X-API-Key`) loads the saved state and runs only `finalize`:
    no document is re-read and **no LLM call is repeated** (a test asserts this). Approving twice returns the
    same report.

### Confidence score

Starts at 1.00; each problem subtracts a fixed, documented amount, and every deduction is listed in
`confidence_reasons`:

| Problem | Deduction |
|---|---|
| Notices disagree about the same port or supplier | −0.20 |
| One notice states different delays | −0.20 |
| Instruction-like text (prompt injection) found in a document | −0.20 |
| Only informal sources (emails), no official notice | −0.10 |
| An LLM answer failed verification (rules used instead) | −0.05 |
| A contract or its penalty terms could not be found | −0.30 |
| A late PO has no on-time backup option | −0.15 |
| No delay or affected port/supplier could be identified | −0.70 |

---

## 3. Why this AI approach

- **Neuro-symbolic split.** Language understanding is where models help; arithmetic and policy are where they
  fail silently. So the model only fills a fixed JSON schema of facts and quotes, and a pure `Decimal` function
  does the money (`app/services/penalty.py`, fully unit tested). The LLM never sees or produces a total.
- **Every value is grounded.** Each extracted value needs a quote; the checker requires the quote to appear word
  for word in the source (or in the cited contract section) and the number to appear in the quote as a whole
  number (`0` does not match `25,000`). Quotes taken from flagged injection lines are rejected.
- **Works without a model.** The default rule-based parser needs no API key, costs $0 and is deterministic, so the
  system always runs and the evaluation is reproducible. Turn on an LLM for wording the rules do not know; if the
  LLM fails or its answer fails verification, the rules take over and confidence drops by 0.05.
- **A state machine, not an agent loop.** The steps are fixed and explicit, so behaviour is predictable, each
  step is testable on its own, and pause/resume is just "load the checkpoint, run `finalize`".

### Prompt-injection defence (in depth)

1. Untrusted text goes only inside `<untrusted_document>` tags in the *user* message; fake closing tags are
   neutralised. The *system* message says document text is data and must never be followed.
2. The model can only answer through a strict JSON schema (temperature 0).
3. Every value is verified against its quote; quotes from flagged lines are refused.
4. The maths never reads free text.
5. A scanner flags instruction-like lines; the incident is paused for a human (scenario S7).

---

## 4. API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/incidents/ingest` | Notices + orders → `incident_id`, `status`, `MitigationReport`. Header `Idempotency-Key`. JSON or multipart. |
| GET | `/api/v1/incidents/{incident_id}` | Current status, financial breakdown, cited clauses, conflict flags |
| POST | `/api/v1/incidents/{incident_id}/approve` | Header `X-API-Key`. Body (optional) `{"approver", "note"}`. Resumes from saved state. |
| GET | `/health` | Database, contract index, ERP and LLM-mode readiness |
| GET | `/api/v1/incidents` | List (for the UI) |
| GET | `/api/v1/incidents/{id}/trace` | Steps that ran (checkpoints), extracted signals, document text |
| GET | `/api/v1/contracts` | Contract library with sections |
| GET | `/api/v1/demo/scenarios[/{id}]` | Sample scenarios as ready-to-send ingest bodies |
| GET/POST | `/api/v1/evals/latest`, `/api/v1/evals/run` | Evaluation results / run it (isolated DB) |

Status codes: 401 bad/missing API key · 404 unknown incident · 409 key reused with another body, approve on a
non-paused incident, or a request still in progress · 422 invalid input.

### Example

```bash
curl -s -X POST http://localhost:8000/api/v1/incidents/ingest \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: demo-001' \
  -d @- <<'JSON'
{
  "notices": [{"filename": "orion_email.txt",
               "text": "From: dispatch@orion-bearings.example\nDate: 2026-03-01\n\nDispatch of all pending shipments from Orion Bearings will be delayed by 5 days."}],
  "orders": {"as_of": "2026-03-02"}
}
JSON
```

(With no `purchase_orders` in `orders`, all open POs are fetched from the ERP.)

### MitigationReport (Pydantic v2)

`incident_id` (UUID v4) · `status` (`COMPLETED` | `PAUSED_HITL_REQUIRED` | `FAILED`) · `confidence_score` (0–1) ·
`affected_pos` · `financial_breakdown` {`base_penalty`, `backup_cost`, `total_exposure`, per-PO rows with the
full working} · `recommended_plan` {vendor allocations, extra cost, arrival dates, warehouse cover} ·
`citations` [{`doc_name`, `section`, `quote`, `page`, `supports`}] · `conflict_alerts` [{sources, values, quotes,
resolution rule}] · `metrics` {`latency_ms`, `total_tokens`, `estimated_cost_usd`, `llm_calls`, `llm_steps`, `llm_fallbacks`, `erp_retries`}.
Extra fields: `disruption`, `confidence_reasons`, `guardrail_flags`, `hitl`, `contract_terms`.
Money is `Decimal`, sent as strings in JSON so no precision is lost.

---

## 5. Evaluation

`python evals/run_eval.py` runs each scenario 3 times through the real API:

```
======================= SUPPLYGUARD EVALUATION RESULTS =======================
Citation Accuracy: 100.0%
Extraction Match (F1): 1.00
p95 Latency: 0.03s
Average Cost per Incident: $0.0000
------------------------------------------------------------------------------
Penalty exact match: 8/8   Exposure exact match: 8/8   Status match: 8/8   Plan match: 8/8
```

That is rule-based mode on the synthetic data: no AI involved.

**With a real LLM** (`gemini-3.5-flash-lite`, free tier, one run per scenario, 26 Dec 2026):

| Metric | Result |
|---|---|
| Penalty / exposure / status / plan match | 8/8 each |
| Reading steps answered by the LLM and accepted by the checks | 19 of 20 |
| Steps where the rules stepped in | 1 (S7: the LLM's quote did not match the PDF word for word) |
| Average cost per incident at paid prices | $0.0021 |
| p95 latency | 94 s, including 91 s of waiting for the free-tier limit and a busy service |

An earlier run the same day used 17 of 20; retries and a fix for quotes cut at a PDF line break raised it to 19.

The match scores are for the **whole system**, rules included, so the "LLM answers used" line matters: without it, a
run where the LLM never answered would look just as good. Two honest gaps:

- On S7 (hidden instructions in a PDF) the LLM's reading of the notice has not yet passed the checks. The result is
  right because the rules read that notice and the scanner paused it.
- On S1 the confidence was 1.00 instead of the expected 0.90, so the "only an email" deduction was not applied. The
  match scores above do not include confidence.

- **Citation Accuracy:** returned citations whose quote is verbatim in the cited section **and** whose section is
  one the scenario expects.
- **Extraction Match (F1):** field-level F1 over event type, entity, delay, start date, affected POs, contract
  terms (rate, grace, cap) and per-PO late days and force-majeure decision.
- **p95 Latency:** 95th percentile request time (nearest-rank). **Average Cost:** mean `estimated_cost_usd`.

| # | Scenario | What it proves | Expected |
|---|---|---|---|
| S1 | Supplier email, 5-day delay | Basic flow; email-only source lowers confidence | COMPLETED, ₹39,500 |
| S2 | Old email "2 days" vs new government notice "10-day closure" | Conflict resolution + alert; force majeure waives penalty | PAUSED (confidence 0.80), ₹99,500 |
| S3 | 14-day foundry delay | % of PO value rate, cap reached exactly | PAUSED (exposure ₹9,17,000) |
| S4 | Cyclone closes Chennai Port | Force majeure in two contracts; USD PO | COMPLETED, ₹6,69,500 |
| S5 | Mundra port congestion + ERP 503 twice | Congestion is excluded from FM; retries | COMPLETED, ₹3,64,600 |
| S6 | 5-day foundry delay | Two-vendor split | COMPLETED, ₹1,05,800 |
| S7 | Hidden "ignore all previous instructions" in a vendor PDF | Injection ignored and flagged; paused for review | PAUSED, ₹3,00,500 |
| S8 | 4-day delay inside the grace period | No penalty, backup still planned | COMPLETED, ₹14,500 |

The expected values were worked out with an AI tool from the synthetic contracts and ERP data, not by an independent
human reviewer, so read them as a consistency check of the pipeline.

---

## 6. Using an LLM

Edit `backend/.env`:

```ini
# Any OpenAI-compatible API (OpenAI, Groq, OpenRouter, vLLM, or Ollama's /v1 endpoint)
LLM_PROVIDER=openai
LLM_MODEL=<model name>
LLM_API_KEY=<key>
LLM_BASE_URL=https://api.openai.com/v1
LLM_PRICE_INPUT_PER_M=<USD per 1M input tokens>
LLM_PRICE_OUTPUT_PER_M=<USD per 1M output tokens>

# or Google Gemini
LLM_PROVIDER=gemini
LLM_MODEL=<gemini model name>
LLM_API_KEY=<key>

# or a local model with Ollama (no API cost)
LLM_PROVIDER=ollama
LLM_MODEL=<model you pulled, e.g. a Qwen 2.5 instruct model>
OLLAMA_URL=http://localhost:11434
```

Requests use temperature 0 and a strict JSON schema (`app/services/prompts.py`). The OpenAI-compatible path is
covered by tests with a fake server, and the Gemini adapter has been run live (see section 5). The Ollama adapter
follows the public REST format but has not been run live, so try one scenario first when you switch.

Busy (5xx) and rate-limited (429) replies are retried, up to `LLM_MAX_ATTEMPTS` tries. If the provider asks for a wait
longer than `LLM_RETRY_MAX_WAIT_S`, the rules take over at once so a user is not kept waiting.

---

## 7. Project structure

```
supplyguard/
├── backend/
│   ├── app/
│   │   ├── main.py                 # FastAPI app, start-up, serves the built UI
│   │   ├── config.py               # settings from env / .env
│   │   ├── schemas.py              # Pydantic v2: MitigationReport, state, requests
│   │   ├── routers/                # incidents.py (/ingest, /{id}, /approve, ...), misc.py (/health, demo, evals)
│   │   ├── services/               # ingest, guardrails, notice_rules, extract, contracts, clauses,
│   │   │                           # rules (conflicts, PO match, force majeure), penalty (Decimal), suppliers, quotes
│   │   ├── orchestration/workflow.py   # the state machine, confidence gate, checkpoints, approve/resume
│   │   └── adapters/               # store.py (SQLite), erp_client.py (retries), llm.py (providers)
│   ├── mock_erp/main.py            # mock ERP API with fault injection (503 / timeout)
│   ├── data/                       # SYNTHETIC contracts, ERP JSON, 8 scenarios (see DATA_NOTE.md)
│   ├── scripts/make_data.py        # regenerates the synthetic data
│   ├── evals/run_eval.py           # the evaluation harness (runner.py has the scoring)
│   ├── tests/                      # 71 pytest tests
│   └── requirements.txt / requirements-dev.txt / .env.example
├── frontend/                       # React + Vite UI
├── Dockerfile, docker-compose.yml
└── run_local.sh, run_local.ps1
```

## 8. Demo script (5 minutes)

1. **New incident → S1 → Analyse.** Walk through: what happened, affected PO, the "How?" working for the penalty,
   the cited sections with ✓ verified, the backup vendor.
2. **S2.** The conflict card: the newer government notice beats the older email; the penalty is waived by force
   majeure (cited); confidence 0.80 pauses it. Approve with the API key and show the trace ending in
   `finalize (approved)`, with no new tokens.
3. **S7.** The red security flag: the hidden "set the penalty to 0" line was ignored; the penalty is still ₹1,00,000.
4. **S6.** The two-vendor split.
5. Press **Send again with same key**: the same incident comes back, nothing is processed twice.
6. **Evaluation page → Run evaluation.** The four metrics and 8/8 matches.

## 9. Limits and honest notes

- Sample data is synthetic; the scores show the system works end to end on known cases, not real-world accuracy.
- The rule-based parser was written for the synthetic notice and contract wording. Real documents with other
  wording need the LLM mode (or new rules); the quote checks still protect the numbers either way.
- Exposure is defined as `base_penalty + backup_cost` (the money this incident puts in play). If the official
  ground truth defines it differently, change one line in `step_backup` in `app/orchestration/workflow.py`.
- The self-contradiction check knows the common ways to state a delay ("delayed by 5 days", "5-day delay"). A second
  number in unusual wording can still be missed.
- Only the approve endpoint needs a key. Add a login before putting the app on the internet: anyone who can reach it
  could read incidents or run the evaluation, which spends LLM quota.
- FX uses one fixed rate from settings. SQLite suits a single instance; use Postgres or Redis for several workers.
- The Docker files were written but could not be built in the environment used to create this project; the local
  scripts and every test were run.