"""Pydantic v2 models: requests, the workflow state and the MitigationReport output contract."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------- ERP shapes
class PurchaseOrder(BaseModel):
    po_id: str
    customer_id: str = ""
    customer_name: str = ""
    contract_id: str
    sku: str
    item: str = ""
    quantity: int = Field(gt=0)
    unit_price: Decimal
    currency: str = "INR"
    inbound_unit_cost: Decimal
    supplier_id: str = ""
    supplier_name: str = ""
    origin_port: str = ""
    inbound_eta: date
    required_by: date
    warehouse_id: str = ""
    status: str = "OPEN"

    @property
    def value(self) -> Decimal:
        return self.unit_price * self.quantity


class OrdersPayload(BaseModel):
    as_of: Optional[date] = None
    purchase_orders: Optional[list[PurchaseOrder]] = None


class Vendor(BaseModel):
    vendor_id: str
    name: str
    sku: str
    unit_price: Decimal
    currency: str = "INR"
    available_qty: int
    lead_time_days: int
    freight: Decimal = Decimal("0")


# --------------------------------------------------------------------------- request
class NoticeIn(BaseModel):
    filename: str = "notice.txt"
    text: Optional[str] = None          # plain text or email
    pdf_base64: Optional[str] = None    # a PDF, base64-encoded


class IngestJSON(BaseModel):
    notices: list[NoticeIn] = Field(min_length=1)
    orders: OrdersPayload = Field(default_factory=OrdersPayload)


class ApproveIn(BaseModel):
    approver: str = "manager"
    note: str = ""


# --------------------------------------------------------------------------- report parts
class Status(str, Enum):
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    PAUSED_HITL_REQUIRED = "PAUSED_HITL_REQUIRED"
    FAILED = "FAILED"


class Citation(BaseModel):
    doc_name: str
    section: str
    quote: str
    contract_id: str = ""
    supports: str = ""          # which value the quote supports, e.g. "rate", "grace", "cap", "force_majeure"
    page: Optional[int] = None
    verified: bool = True


class ConflictSource(BaseModel):
    document: str
    source_kind: str
    issued_at: Optional[str] = None
    value: Any = None
    quote: str = ""


class ConflictAlert(BaseModel):
    field: str
    entity: str
    sources: list[ConflictSource]
    chosen_value: Any = None
    resolution_rule: str


class POFinancial(BaseModel):
    po_id: str
    contract_id: str
    currency: str
    po_value: Decimal
    original_due: date
    new_delivery: date
    late_days: int
    grace_days: int
    chargeable_days: int
    rate_description: str
    uncapped_penalty: Decimal
    cap: Optional[Decimal] = None
    force_majeure: bool
    penalty: Decimal
    penalty_inr: Decimal
    backup_cost: Decimal
    backup_cost_inr: Decimal
    explanation: str


class FinancialBreakdown(BaseModel):
    currency: str = "INR"
    base_penalty: Decimal
    backup_cost: Decimal
    total_exposure: Decimal
    fx_rates_to_inr: dict[str, Decimal] = {}
    per_po: list[POFinancial] = []
    formula: str = ("penalty = 0 if force majeure else min(cap, max(0, late_days - grace_days) x daily_rate); "
                    "backup_cost = backup purchase + freight - original inbound cost; "
                    "total_exposure = base_penalty + backup_cost (all in INR)")


class Allocation(BaseModel):
    po_id: str
    vendor_id: str
    vendor_name: str
    quantity: int
    unit_price: Decimal
    currency: str
    freight: Decimal
    arrival_date: date
    purchase_cost: Decimal
    extra_cost: Decimal


class RecommendedPlan(BaseModel):
    summary: str
    allocations: list[Allocation] = []
    warehouse_cover: list[dict] = []
    unresolved_pos: list[str] = []
    extra_cost_inr: Decimal = Decimal("0")
    latest_arrival: Optional[date] = None


class Metrics(BaseModel):
    latency_ms: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    llm_calls: int = 0
    llm_steps: int = 0        # reading steps given to the LLM
    llm_fallbacks: int = 0    # ... of which the rules had to do instead
    erp_retries: int = 0


class Disruption(BaseModel):
    event_type: str
    entity_type: str
    entity: str
    delay_days: int
    start_date: date
    causes: list[str] = []
    source_document: str = ""


class HITL(BaseModel):
    required: bool = False
    reasons: list[str] = []
    approved_by: Optional[str] = None
    approved_at: Optional[str] = None
    note: str = ""


class MitigationReport(BaseModel):
    incident_id: str
    status: Status
    confidence_score: float = Field(ge=0.0, le=1.0)
    affected_pos: list[str] = []
    financial_breakdown: Optional[FinancialBreakdown] = None
    recommended_plan: Optional[RecommendedPlan] = None
    citations: list[Citation] = []
    conflict_alerts: list[ConflictAlert] = []
    metrics: Metrics = Field(default_factory=Metrics)
    # extra, beyond the required contract
    disruption: Optional[Disruption] = None
    confidence_reasons: list[str] = []
    guardrail_flags: list[str] = []
    hitl: HITL = Field(default_factory=HITL)
    extraction_mode: str = "rules"
    contract_terms: list[dict] = []
    created_at: Optional[str] = None
    error: Optional[str] = None


class IngestResponse(BaseModel):
    incident_id: str
    status: Status
    report: MitigationReport
    idempotent_replay: bool = False


class IncidentSummary(BaseModel):
    incident_id: str
    status: Status
    created_at: str
    updated_at: str
    confidence_score: Optional[float] = None
    total_exposure: Optional[Decimal] = None
    affected_pos: list[str] = []
    title: str = ""


# --------------------------------------------------------------------------- internal workflow state
class Signal(BaseModel):
    """One disruption fact pulled from one notice."""
    document: str
    source_kind: Literal["official_authority", "supplier_official", "email", "informal"]
    issued_at: Optional[date] = None
    event_type: str                      # supplier_delay | port_closure | port_congestion | other
    entity_type: Literal["port", "supplier", "unknown"] = "unknown"
    entity: str = ""
    delay_days: Optional[int] = None
    start_date: Optional[date] = None
    causes: list[str] = []
    quotes: dict[str, str] = {}
    verified: bool = True


class ContractTerms(BaseModel):
    contract_id: str
    doc_name: str
    rate_type: Literal["fixed_per_day", "percent_of_po_value_per_day"]
    rate_value: Decimal
    rate_currency: Optional[str] = None
    grace_days: int
    cap_type: Literal["percent_of_po_value", "fixed_amount", "none"]
    cap_value: Optional[Decimal] = None
    cap_currency: Optional[str] = None
    fm_covered_text: str = ""
    fm_excluded_text: str = ""
    citations: list[Citation] = []


class Document(BaseModel):
    doc_id: str
    filename: str
    kind: Literal["pdf", "text"]
    text: str


class IncidentState(BaseModel):
    incident_id: str
    created_at: str
    as_of: date
    documents: list[Document] = []
    orders: list[PurchaseOrder] = []
    steps_done: list[str] = []
    signals: list[Signal] = []
    disruption: Optional[Disruption] = None
    conflicts: list[ConflictAlert] = []
    guardrail_flags: list[str] = []
    affected: list[dict] = []            # {po_id, new_delivery, late_days}
    contract_terms: dict[str, ContractTerms] = {}
    financial: Optional[FinancialBreakdown] = None
    plan: Optional[RecommendedPlan] = None
    confidence: float = 1.0
    confidence_reasons: list[str] = []
    hitl: HITL = Field(default_factory=HITL)
    status: Status = Status.PROCESSING
    extraction_mode: str = "rules"
    tokens_in: int = 0
    tokens_out: int = 0
    llm_calls: int = 0
    llm_steps: int = 0
    llm_fallbacks: int = 0
    erp_retries: int = 0
    latency_ms: int = 0
    error: Optional[str] = None
