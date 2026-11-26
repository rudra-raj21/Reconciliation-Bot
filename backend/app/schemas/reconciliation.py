from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.document import BBox


class DiscrepancyItem(BaseModel):
    code: str  # BEC_BANK_MISMATCH | NEAR_DUPLICATE_INVOICE | QTY_OVERBILL | DAMAGED_GOODS_BILLED | UNPLANNED_SURCHARGE | PRICE_VARIANCE | MATH_ERROR | MISSING_PO | MISSING_GRN
    severity: str  # CRITICAL | HIGH | MEDIUM | LOW
    title: str
    explanation: str
    financial_impact: Decimal = Decimal("0.0000")
    po_bbox: BBox | None = None
    grn_bbox: BBox | None = None
    invoice_bbox: BBox | None = None
    po_document_id: int | None = None
    grn_document_id: int | None = None
    invoice_document_id: int | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class LineAlignmentItem(BaseModel):
    po_line_id: int | None = None
    grn_line_id: int | None = None
    inv_line_id: int
    sku: str | None = None
    po_description: str | None = None
    grn_description: str | None = None
    inv_description: str
    alignment_confidence: Decimal = Decimal("1.000")
    alignment_reasoning: str
    uom_conversion_note: str | None = None
    ordered_qty: Decimal = Decimal("0")
    accepted_qty: Decimal = Decimal("0")
    rejected_qty: Decimal = Decimal("0")
    billed_qty: Decimal = Decimal("0")
    credited_qty: Decimal = Decimal("0")
    po_unit_price: Decimal = Decimal("0")
    inv_unit_price: Decimal = Decimal("0")


class OverrideRequest(BaseModel):
    reason: str = Field(min_length=3)
    approver: str = "AP Controller"


class RejectRequest(BaseModel):
    reason: str = Field(min_length=3)
    reviewer: str = "AP Controller"


class AuditEventOut(BaseModel):
    id: int
    case_id: int | None
    document_id: int | None
    step_name: str
    from_state: str | None
    to_state: str | None
    actor: str
    message: str
    payload_json: dict[str, Any]
    document_sha256: str | None
    duration_ms: int
    created_at: datetime
