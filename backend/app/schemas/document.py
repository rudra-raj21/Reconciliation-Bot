from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


DocType = Literal["PO", "GRN", "INVOICE", "CREDIT_NOTE"]
SurchargeCategory = Literal["FREIGHT", "CUSTOMS", "FUEL", "RUSH", "OTHER"]


class BBox(BaseModel):
    """Normalized bounding box in [0.0, 1.0] relative to page/image dimensions."""

    page_number: int = Field(default=1, ge=1)
    ymin: float = Field(ge=0.0, le=1.0)
    xmin: float = Field(ge=0.0, le=1.0)
    ymax: float = Field(ge=0.0, le=1.0)
    xmax: float = Field(ge=0.0, le=1.0)

    @classmethod
    def from_gemini_1000(cls, page_number: int, coords: list[float | int]) -> "BBox":
        if len(coords) != 4:
            raise ValueError(f"Expected 4 bbox coordinates, got {coords!r}")
        ymin, xmin, ymax, xmax = [max(0.0, min(1.0, float(c) / 1000.0)) for c in coords]
        return cls(page_number=page_number, ymin=ymin, xmin=xmin, ymax=ymax, xmax=xmax)


class ExtractedField(BaseModel):
    value: Any
    confidence: Decimal = Field(default=Decimal("1.000"), ge=Decimal("0"), le=Decimal("1"))
    bbox: BBox | None = None

    @field_validator("confidence", mode="before")
    @classmethod
    def _coerce_conf(cls, v: Any) -> Decimal:
        return v if isinstance(v, Decimal) else Decimal(str(v))


def _to_decimal(v: Any) -> Decimal:
    if v is None:
        return Decimal("0")
    if isinstance(v, Decimal):
        return v
    return Decimal(str(v))


class ExtractedLineItem(BaseModel):
    line_id: str
    sku: str | None = None
    description: str
    quantity: Decimal
    accepted_quantity: Decimal | None = None
    rejected_quantity: Decimal | None = None
    rejection_reason: str | None = None
    uom: str = "UNIT"
    pack_factor: Decimal = Decimal("1")
    normalized_uom: str = "UNIT"
    unit_price: Decimal = Decimal("0")
    line_total: Decimal = Decimal("0")
    is_surcharge: bool = False
    surcharge_category: SurchargeCategory | None = None
    confidence: Decimal = Decimal("1.000")
    bbox: BBox | None = None

    @field_validator(
        "quantity",
        "pack_factor",
        "unit_price",
        "line_total",
        "confidence",
        mode="before",
    )
    @classmethod
    def _coerce_req_dec(cls, v: Any) -> Decimal:
        return _to_decimal(v)

    @field_validator("accepted_quantity", "rejected_quantity", mode="before")
    @classmethod
    def _coerce_opt_dec(cls, v: Any) -> Decimal | None:
        if v is None:
            return None
        return _to_decimal(v)


class ExtractedSurcharge(BaseModel):
    description: str
    category: SurchargeCategory = "OTHER"
    amount: Decimal
    confidence: Decimal = Decimal("1.000")
    bbox: BBox | None = None

    @field_validator("amount", "confidence", mode="before")
    @classmethod
    def _coerce_dec(cls, v: Any) -> Decimal:
        return _to_decimal(v)


class ExtractedDocSchema(BaseModel):
    doc_type: DocType
    doc_number: str
    po_number: str | None = None
    vendor_name: str
    vendor_tax_id: str | None = None
    vendor_bank_account: str | None = None
    issue_date: date | None = None
    due_date: date | None = None
    payment_terms: str | None = None
    currency: str = "USD"
    subtotal: Decimal = Decimal("0")
    tax_amount: Decimal = Decimal("0")
    surcharges: list[ExtractedSurcharge] = Field(default_factory=list)
    grand_total: Decimal = Decimal("0")
    line_items: list[ExtractedLineItem] = Field(default_factory=list)
    field_metadata: dict[str, ExtractedField] = Field(default_factory=dict)

    @field_validator("subtotal", "tax_amount", "grand_total", mode="before")
    @classmethod
    def _coerce_totals(cls, v: Any) -> Decimal:
        return _to_decimal(v)
