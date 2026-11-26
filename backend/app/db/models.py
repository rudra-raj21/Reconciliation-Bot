from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.db.types import ExactDecimal


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Vendor(Base):
    __tablename__ = "vendors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    vendor_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    tax_id: Mapped[str] = mapped_column(String(64), nullable=False)
    tier: Mapped[str] = mapped_column(String(32), nullable=False, default="STANDARD")  # TIER_1 | TIER_2 | STANDARD
    bank_account_number: Mapped[str] = mapped_column(String(64), nullable=False)
    bank_routing_code: Mapped[str] = mapped_column(String(64), nullable=False)
    historical_invoice_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    historical_discrepancy_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    risk_score: Mapped[Decimal] = mapped_column(ExactDecimal(5, 2), nullable=False, default=Decimal("0.00"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    documents: Mapped[list["Document"]] = relationship(back_populates="vendor")


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sha256_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    doc_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)  # PO | GRN | INVOICE | CREDIT_NOTE
    doc_number: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    po_number_ref: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    vendor_id: Mapped[int | None] = mapped_column(ForeignKey("vendors.id"), nullable=True, index=True)
    vendor_name_raw: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    vendor_tax_id_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    vendor_bank_account_raw: Mapped[str | None] = mapped_column(String(64), nullable=True)
    issue_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    payment_terms: Mapped[str | None] = mapped_column(String(64), nullable=True)
    currency: Mapped[str] = mapped_column(String(16), nullable=False, default="USD")
    subtotal: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    tax_amount: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    surcharge_total: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    grand_total: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False, default="application/pdf")
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    ingestion_channel: Mapped[str] = mapped_column(String(32), nullable=False, default="UPLOAD")  # UPLOAD | EMAIL | ERP | DEMO
    avg_confidence: Mapped[Decimal] = mapped_column(ExactDecimal(4, 3), nullable=False, default=Decimal("1.000"))
    extraction_payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    line_item_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="", index=True)
    scenario_tag: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    is_historical_paid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    vendor: Mapped[Vendor | None] = relationship(back_populates="documents")
    lines: Mapped[list["DocumentLine"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="DocumentLine.line_index"
    )


class DocumentLine(Base):
    __tablename__ = "document_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    line_index: Mapped[int] = mapped_column(Integer, nullable=False)
    sku: Mapped[str | None] = mapped_column(String(128), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    accepted_quantity: Mapped[Decimal | None] = mapped_column(ExactDecimal(18, 4), nullable=True)
    rejected_quantity: Mapped[Decimal | None] = mapped_column(ExactDecimal(18, 4), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    uom_raw: Mapped[str] = mapped_column(String(64), nullable=False, default="UNIT")
    pack_factor: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("1.0000"))
    normalized_uom: Mapped[str] = mapped_column(String(32), nullable=False, default="UNIT")
    normalized_qty: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    unit_price: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    normalized_unit_price: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    line_total: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    is_surcharge: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    surcharge_category: Mapped[str | None] = mapped_column(String(32), nullable=True)  # FREIGHT | CUSTOMS | FUEL | RUSH | OTHER
    confidence: Mapped[Decimal] = mapped_column(ExactDecimal(4, 3), nullable=False, default=Decimal("1.000"))
    bbox_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    document: Mapped[Document] = relationship(back_populates="lines")


class PoLineLedger(Base):
    __tablename__ = "po_line_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    po_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    po_line_id: Mapped[int] = mapped_column(ForeignKey("document_lines.id", ondelete="CASCADE"), unique=True, nullable=False)
    sku: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ordered_qty: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    cumulative_received_qty: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    cumulative_accepted_qty: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    cumulative_rejected_qty: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    cumulative_billed_qty: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    cumulative_credited_qty: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    po_unit_price: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    entries: Mapped[list["PoLineLedgerEntry"]] = relationship(
        back_populates="ledger", cascade="all, delete-orphan"
    )


class PoLineLedgerEntry(Base):
    """Idempotent child ledger entries keyed by (po_line_id, document_id, entry_type).

    Re-evaluating held invoices or re-reconciling after a Credit Note upserts the
    document's specific row and recomputes PoLineLedger totals without double counting.
    """

    __tablename__ = "po_line_ledger_entries"
    __table_args__ = (
        UniqueConstraint("po_line_id", "document_id", "entry_type", name="uq_ledger_entry_doc"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ledger_id: Mapped[int] = mapped_column(ForeignKey("po_line_ledger.id", ondelete="CASCADE"), nullable=False, index=True)
    po_line_id: Mapped[int] = mapped_column(ForeignKey("document_lines.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    entry_type: Mapped[str] = mapped_column(String(32), nullable=False)  # GRN_RECEIPT | INVOICE_BILL | CREDIT_NOTE
    received_qty: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    accepted_qty: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    rejected_qty: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    billed_qty: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    credited_qty: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    ledger: Mapped[PoLineLedger] = relationship(back_populates="entries")


class ReconciliationCase(Base):
    __tablename__ = "reconciliation_cases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_number: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    invoice_document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    po_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"), nullable=True, index=True)
    vendor_id: Mapped[int | None] = mapped_column(ForeignKey("vendors.id"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="INGESTED", index=True)
    linking_method: Mapped[str] = mapped_column(String(32), nullable=False, default="UNLINKED")  # EXACT_PO | FUZZY_INFERRED | UNLINKED
    original_billed_total: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    credit_adjusted_total: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    net_payable_amount: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    variance_amount: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    overbill_prevented_amount: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    fraud_prevented_amount: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    discount_eligible_amount: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    discount_deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    annualized_yield_pct: Mapped[Decimal | None] = mapped_column(ExactDecimal(8, 2), nullable=True)
    root_cause_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    discrepancies_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    line_alignments_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    applied_policy_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    override_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    scenario_tag: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class CaseLinkedDocument(Base):
    __tablename__ = "case_linked_documents"
    __table_args__ = (
        UniqueConstraint("case_id", "document_id", "role", name="uq_case_doc_role"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("reconciliation_cases.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False)  # PO | GRN | INVOICE | CREDIT_NOTE
    link_confidence: Mapped[Decimal] = mapped_column(ExactDecimal(4, 3), nullable=False, default=Decimal("1.000"))
    link_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")


class Policy(Base):
    __tablename__ = "policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    natural_language_rule: Mapped[str] = mapped_column(Text, nullable=False)
    compiled_rule_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class InboxMessage(Base):
    __tablename__ = "inbox_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("reconciliation_cases.id", ondelete="CASCADE"), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(32), nullable=False, default="EMAIL")  # EMAIL | SLACK
    direction: Mapped[str] = mapped_column(String(32), nullable=False, default="OUTBOUND")  # OUTBOUND | INBOUND
    recipient_type: Mapped[str] = mapped_column(String(32), nullable=False, default="VENDOR")  # VENDOR | WAREHOUSE
    recipient_address: Mapped[str] = mapped_column(String(255), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    citations_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    attachment_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="SENT")  # SENT | DRAFT | REPLIED
    approval_status: Mapped[str] = mapped_column(String(32), nullable=False, default="AUTO_SENT")  # AUTO_SENT | PENDING_APPROVAL | APPROVED_SENT | REJECTED_DRAFT
    delivery_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="SIMULATED")  # LIVE_SMTP | LIVE_SLACK | SANDBOX_REDIRECT | SIMULATED
    message_id_header: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    in_reply_to_header: Mapped[str | None] = mapped_column(String(255), nullable=True)
    detected_intent: Mapped[str | None] = mapped_column(String(64), nullable=True)
    intent_confidence: Mapped[Decimal | None] = mapped_column(ExactDecimal(4, 3), nullable=True)
    intent_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    sla_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class WarehouseMagicLink(Base):
    __tablename__ = "warehouse_magic_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("reconciliation_cases.id", ondelete="CASCADE"), nullable=False, index=True)
    po_document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="SET NULL"), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_payload_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class ProcessedEmail(Base):
    __tablename__ = "processed_emails"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    message_id: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    imap_uid: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    sender: Mapped[str] = mapped_column(String(255), nullable=False)
    subject: Mapped[str] = mapped_column(String(512), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    route_type: Mapped[str] = mapped_column(String(64), nullable=False)  # CASE_REPLY | DOCUMENT_HARVEST | IGNORED_NO_ATTACHMENTS
    attachment_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    linked_case_numbers_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    harvested_docs_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    processing_status: Mapped[str] = mapped_column(String(32), nullable=False, default="PROCESSED")  # PROCESSED | ERROR
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class RuntimeSetting(Base):
    __tablename__ = "runtime_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class ErpGlEntry(Base):
    __tablename__ = "erp_gl_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("reconciliation_cases.id", ondelete="CASCADE"), nullable=False, index=True)
    journal_number: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    debit_account: Mapped[str] = mapped_column(String(128), nullable=False)
    credit_account: Mapped[str] = mapped_column(String(128), nullable=False)
    amount: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False)
    discount_captured: Mapped[Decimal] = mapped_column(ExactDecimal(18, 4), nullable=False, default=Decimal("0.0000"))
    payment_schedule_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int | None] = mapped_column(ForeignKey("reconciliation_cases.id", ondelete="CASCADE"), nullable=True, index=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), nullable=True, index=True)
    step_name: Mapped[str] = mapped_column(String(128), nullable=False)
    from_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor: Mapped[str] = mapped_column(String(32), nullable=False, default="BOT")  # BOT | HUMAN | POLICY_ENGINE
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    document_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
