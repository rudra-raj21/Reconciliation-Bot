import hashlib
import json
import re
import time
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import (
    CaseLinkedDocument,
    Document,
    DocumentLine,
    InboxMessage,
    PoLineLedger,
    PoLineLedgerEntry,
    Policy,
    ReconciliationCase,
    Vendor,
)
from app.schemas.document import BBox
from app.schemas.reconciliation import DiscrepancyItem, LineAlignmentItem
from app.services.doc_linker import (
    find_matching_po,
    get_po_credit_notes,
    get_po_grns,
    normalize_ref,
    resolve_vendor,
)
from app.services.erp_ledger import (
    broadcast_roi_update,
    upsert_gl_entry_for_case,
    void_gl_entry_for_case,
)
from app.services.fraud_detector import run_fraud_and_duplicate_checks
from app.services.policy_evaluator import evaluate_policies_for_scope, normalize_surcharge_category
from app.services.semantic_matcher import match_line_to_pool
from app.services.email_transport import send_case_email
from app.services.state_machine import event_bus, record_audit_event, transition_case_state
from app.services.warehouse_portal import create_warehouse_magic_link_and_notify


_EARLY_TERM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*/\s*(\d+)\s+Net\s+(\d+)", re.I)


def compute_early_payment_metrics(
    payment_terms: str | None,
    issue_date,
    net_payable: Decimal,
) -> tuple[Decimal, Any, Decimal | None]:
    """Parse terms like '2/10 Net 30' -> (discount_amount, discount_deadline, annualized_yield_pct)."""
    if not payment_terms or net_payable <= Decimal("0"):
        return Decimal("0.0000"), None, None
    m = _EARLY_TERM_RE.search(payment_terms)
    if not m:
        return Decimal("0.0000"), None, None

    disc_pct = Decimal(m.group(1)) / Decimal("100")
    disc_days = int(m.group(2))
    net_days = int(m.group(3))
    if net_days <= disc_days or disc_pct <= Decimal("0"):
        return Decimal("0.0000"), None, None

    disc_amt = (net_payable * disc_pct).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    deadline = (issue_date + timedelta(days=disc_days)) if issue_date else None
    # Annualized yield = (d / (1 - d)) * (365 / (net_days - disc_days)) * 100
    ann_yield = (
        (disc_pct / (Decimal("1") - disc_pct))
        * (Decimal("365") / Decimal(net_days - disc_days))
        * Decimal("100")
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return disc_amt, deadline, ann_yield


def _bbox_from_json(raw: dict[str, Any] | None) -> BBox | None:
    if not raw:
        return None
    return BBox.model_validate(raw)


def _field_bbox(doc: Document | None, field_name: str) -> BBox | None:
    if not doc:
        return None
    fmeta = (doc.extraction_payload or {}).get("field_metadata", {}).get(field_name)
    if isinstance(fmeta, dict) and fmeta.get("bbox"):
        return BBox.model_validate(fmeta["bbox"])
    return None


def init_po_ledger(db: Session, po_doc: Document) -> list[PoLineLedger]:
    """Initialize PoLineLedger rows idempotently for each product line on a PO."""
    ledgers: list[PoLineLedger] = []
    for line in po_doc.lines:
        if line.is_surcharge:
            continue
        existing = db.scalar(select(PoLineLedger).where(PoLineLedger.po_line_id == line.id))
        if not existing:
            existing = PoLineLedger(
                po_document_id=po_doc.id,
                po_line_id=line.id,
                sku=line.sku,
                ordered_qty=line.normalized_qty,
                po_unit_price=line.normalized_unit_price,
            )
            db.add(existing)
            db.flush()
        ledgers.append(existing)
    return ledgers


def upsert_ledger_entry_and_recompute(
    db: Session,
    *,
    ledger: PoLineLedger,
    document_id: int,
    entry_type: str,
    received_qty: Decimal = Decimal("0"),
    accepted_qty: Decimal = Decimal("0"),
    rejected_qty: Decimal = Decimal("0"),
    billed_qty: Decimal = Decimal("0"),
    credited_qty: Decimal = Decimal("0"),
) -> PoLineLedger:
    """Zero-drift ledger aggregation: upsert entry keyed by (po_line_id, doc, type) and recompute sums."""
    entry = db.scalar(
        select(PoLineLedgerEntry).where(
            PoLineLedgerEntry.po_line_id == ledger.po_line_id,
            PoLineLedgerEntry.document_id == document_id,
            PoLineLedgerEntry.entry_type == entry_type,
        )
    )
    if not entry:
        entry = PoLineLedgerEntry(
            ledger_id=ledger.id,
            po_line_id=ledger.po_line_id,
            document_id=document_id,
            entry_type=entry_type,
        )
        db.add(entry)

    entry.received_qty = received_qty
    entry.accepted_qty = accepted_qty
    entry.rejected_qty = rejected_qty
    entry.billed_qty = billed_qty
    entry.credited_qty = credited_qty
    db.flush()

    sums = db.execute(
        select(
            func.coalesce(func.sum(PoLineLedgerEntry.received_qty), 0),
            func.coalesce(func.sum(PoLineLedgerEntry.accepted_qty), 0),
            func.coalesce(func.sum(PoLineLedgerEntry.rejected_qty), 0),
            func.coalesce(func.sum(PoLineLedgerEntry.billed_qty), 0),
            func.coalesce(func.sum(PoLineLedgerEntry.credited_qty), 0),
        ).where(PoLineLedgerEntry.ledger_id == ledger.id)
    ).one()

    ledger.cumulative_received_qty = Decimal(str(sums[0])).quantize(Decimal("0.0001"))
    ledger.cumulative_accepted_qty = Decimal(str(sums[1])).quantize(Decimal("0.0001"))
    ledger.cumulative_rejected_qty = Decimal(str(sums[2])).quantize(Decimal("0.0001"))
    ledger.cumulative_billed_qty = Decimal(str(sums[3])).quantize(Decimal("0.0001"))
    ledger.cumulative_credited_qty = Decimal(str(sums[4])).quantize(Decimal("0.0001"))
    db.flush()
    return ledger


def _sync_po_grns_and_credits_into_ledger(
    db: Session,
    po_doc: Document,
    extra_grns: list[Document] | None = None,
) -> dict[int, PoLineLedger]:
    """Ensure all PO lines, linked GRNs, and linked Credit Notes are reflected idempotently in PoLineLedger."""
    ledgers = init_po_ledger(db, po_doc)
    ledger_by_po_line = {lg.po_line_id: lg for lg in ledgers}
    po_product_lines = [ln for ln in po_doc.lines if not ln.is_surcharge]

    all_grns_by_id = {g.id: g for g in get_po_grns(db, po_doc)}
    for g in extra_grns or []:
        all_grns_by_id[g.id] = g

    for grn in all_grns_by_id.values():
        for grn_line in grn.lines:
            if grn_line.is_surcharge:
                continue
            po_line, _, _ = match_line_to_pool(grn_line, po_product_lines)
            if po_line and po_line.id in ledger_by_po_line:
                acc = grn_line.accepted_quantity if grn_line.accepted_quantity is not None else grn_line.normalized_qty
                rej = grn_line.rejected_quantity if grn_line.rejected_quantity is not None else Decimal("0")
                upsert_ledger_entry_and_recompute(
                    db,
                    ledger=ledger_by_po_line[po_line.id],
                    document_id=grn.id,
                    entry_type="GRN_RECEIPT",
                    received_qty=grn_line.normalized_qty,
                    accepted_qty=acc,
                    rejected_qty=rej,
                )

    for cn in get_po_credit_notes(db, po_doc):
        for cn_line in cn.lines:
            if cn_line.is_surcharge:
                continue
            po_line, _, _ = match_line_to_pool(cn_line, po_product_lines)
            if po_line and po_line.id in ledger_by_po_line:
                upsert_ledger_entry_and_recompute(
                    db,
                    ledger=ledger_by_po_line[po_line.id],
                    document_id=cn.id,
                    entry_type="CREDIT_NOTE",
                    credited_qty=abs(cn_line.normalized_qty),
                )

    return ledger_by_po_line


def _link_case_doc(db: Session, case_id: int, document_id: int, role: str, confidence: Decimal, reason: str) -> None:
    existing = db.scalar(
        select(CaseLinkedDocument).where(
            CaseLinkedDocument.case_id == case_id,
            CaseLinkedDocument.document_id == document_id,
            CaseLinkedDocument.role == role,
        )
    )
    if not existing:
        db.add(
            CaseLinkedDocument(
                case_id=case_id,
                document_id=document_id,
                role=role,
                link_confidence=confidence,
                link_reason=reason,
            )
        )
        db.flush()


def _discrepancy_signature(discrepancies: list[DiscrepancyItem]) -> str:
    canonical = sorted(
        [
            (
                str(d.code),
                str(d.financial_impact.quantize(Decimal("0.01"))),
                str(d.title),
            )
            for d in discrepancies
        ]
    )
    return hashlib.sha256(json.dumps(canonical, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]


def _ensure_case_outbound_notification(
    db: Session,
    *,
    case: ReconciliationCase,
    invoice: Document,
    po_doc: Document | None,
    vendor: Vendor | None,
    discrepancies: list[DiscrepancyItem],
    actor: str = "BOT",
) -> InboxMessage | None:
    """Create/dispatch tailored outbound notification for DISPUTED or QUARANTINED cases idempotently per discrepancy set."""
    if not discrepancies:
        return None

    sig = _discrepancy_signature(discrepancies)
    existing_msgs = db.scalars(
        select(InboxMessage).where(
            InboxMessage.case_id == case.id,
            InboxMessage.recipient_type == "VENDOR",
            InboxMessage.direction == "OUTBOUND",
        )
    ).all()
    for em in existing_msgs:
        for cit in em.citations_json or []:
            if isinstance(cit, dict) and cit.get("discrepancy_signature") == sig:
                return em
        # Backwards compatibility for messages created without a stored signature when codes match
        existing_codes = sorted(
            str(c.get("code"))
            for c in (em.citations_json or [])
            if isinstance(c, dict) and c.get("code")
        )
        curr_codes = sorted(d.code for d in discrepancies)
        if existing_codes and existing_codes == curr_codes:
            return em

    vname = vendor.name if vendor else (invoice.vendor_name_raw or "Vendor")
    po_num = po_doc.doc_number if po_doc else (invoice.po_number_ref or "PO")
    vendor_email = f"billing@{normalize_ref(vname).lower()[:12]}.com"
    codes = {d.code for d in discrepancies}

    if "BEC_BANK_MISMATCH" in codes:
        master_acct = vendor.bank_account_number if vendor else "Vendor Master Account"
        inv_acct = invoice.vendor_bank_account_raw or "Unverified Bank Account"
        subject = f"Security Hold: Bank Account Verification Required for {invoice.doc_number}"
        body = (
            f"URGENT SECURITY NOTICE — {vname} Billing Team,\n\n"
            f"Payment for invoice {invoice.doc_number} (${invoice.grand_total:,.2f} referencing {po_num}) has been FROZEN under Business Email Compromise (BEC) protection.\n\n"
            f"- Invoice Remittance Account: {inv_acct}\n"
            f"- Verified Vendor Master Account: {master_acct}\n\n"
            "Do NOT resubmit payment instructions via email alone. Please complete out-of-band phone or verified portal confirmation to validate these banking details."
        )
        force_approval = True
    elif any(c in ("QTY_OVERBILL", "DAMAGED_GOODS_BILLED") for c in codes):
        amt = case.overbill_prevented_amount or case.variance_amount
        subject = f"Credit Note Request: {invoice.doc_number} / {po_num} Quantity Discrepancy"
        body = (
            f"Dear {vname} Billing Team,\n\n"
            f"Our automated 3-way reconciliation of {invoice.doc_number} against {po_num} and warehouse GRN(s) detected an overbill:\n"
            + "\n".join(f"- {d.title}: {d.explanation}" for d in discrepancies)
            + f"\n\nPayment is paused pending a Credit Note of ${amt:,.2f}."
        )
        force_approval = False
    else:
        amt = case.variance_amount or invoice.grand_total
        subject = f"Action Required: Invoice {invoice.doc_number} Placed on Hold"
        body = (
            f"Dear {vname} Billing Team,\n\n"
            f"Payment Hold & Discrepancy Notice: Invoice {invoice.doc_number} (${invoice.grand_total:,.2f} referencing {po_num}) "
            f"has been placed on QUARANTINED hold by our automated reconciliation & policy controls:\n\n"
            + "\n".join(f"- [{d.code}] {d.title}: {d.explanation}" for d in discrepancies)
            + f"\n\nHeld Variance / Impact: ${amt:,.2f}.\n"
            "Please reply to this thread attaching either a Credit Note PDF or a Revised Invoice PDF to release payment."
        )
        force_approval = False

    citations = [
        {**d.model_dump(mode="json"), "discrepancy_signature": sig}
        if idx == 0
        else d.model_dump(mode="json")
        for idx, d in enumerate(discrepancies)
    ]

    return send_case_email(
        db,
        case=case,
        recipient_type="VENDOR",
        recipient_address=vendor_email,
        subject=subject,
        body=body,
        citations=citations,
        auto_tiered=True,
        force_approval=force_approval,
        actor=actor,
    )


def _ensure_inbox_notification(
    db: Session,
    *,
    case: ReconciliationCase,
    recipient_type: str,
    recipient_address: str,
    subject: str,
    body: str,
    citations: list[dict[str, Any]],
) -> None:
    existing = db.scalar(
        select(InboxMessage).where(
            InboxMessage.case_id == case.id,
            InboxMessage.recipient_type == recipient_type,
            InboxMessage.direction == "OUTBOUND",
        )
    )
    if existing:
        return
    send_case_email(
        db,
        case=case,
        recipient_type=recipient_type,
        recipient_address=recipient_address,
        subject=subject,
        body=body,
        citations=citations,
        auto_tiered=True,
        actor="BOT",
    )


def reconcile_invoice_case(db: Session, invoice: Document, *, actor: str = "BOT") -> ReconciliationCase:
    """Execute full 3-layer hybrid reconciliation for an Invoice document."""
    t0 = time.perf_counter()
    case = db.scalar(select(ReconciliationCase).where(ReconciliationCase.invoice_document_id == invoice.id))
    if not case:
        case = ReconciliationCase(
            case_number=f"CASE-{invoice.doc_number}",
            invoice_document_id=invoice.id,
            vendor_id=invoice.vendor_id,
            status="EXTRACTED",
            original_billed_total=invoice.grand_total,
            net_payable_amount=invoice.grand_total,
            scenario_tag=invoice.scenario_tag,
        )
        db.add(case)
        db.flush()
        record_audit_event(
            db,
            step_name="CASE_INITIALIZED",
            message=f"Initialized reconciliation case {case.case_number} for {invoice.doc_number}.",
            case_id=case.id,
            case_number=case.case_number,
            document_id=invoice.id,
            from_state="INGESTED",
            to_state="EXTRACTED",
            actor=actor,
            document_sha256=invoice.sha256_hash,
        )

    _link_case_doc(db, case.id, invoice.id, "INVOICE", Decimal("1.000"), "Primary invoice document")
    vendor = db.get(Vendor, invoice.vendor_id) if invoice.vendor_id else None

    # Layer 1: Document Linking (respect manual links first)
    manual_po_link = db.scalar(
        select(CaseLinkedDocument).where(
            CaseLinkedDocument.case_id == case.id,
            CaseLinkedDocument.role == "PO",
            CaseLinkedDocument.link_reason.like("Manual link%"),
        )
    )
    if manual_po_link:
        po_doc = db.get(Document, manual_po_link.document_id)
        link_method = "MANUAL_LINK"
        link_conf = Decimal("1.000")
        link_reason = manual_po_link.link_reason
    else:
        po_doc, link_method, link_conf, link_reason = find_matching_po(db, invoice)
    case.linking_method = link_method

    if not po_doc:
        disc = DiscrepancyItem(
            code="MISSING_PO",
            severity="MEDIUM",
            title="Purchase Order Not Yet Ingested",
            explanation=f"No matching PO found for {invoice.doc_number} (ref: {invoice.po_number_ref or 'N/A'}). Case held in INVESTIGATING.",
            financial_impact=Decimal("0.0000"),
            invoice_bbox=_field_bbox(invoice, "po_number") or _field_bbox(invoice, "doc_number"),
            invoice_document_id=invoice.id,
        )
        case.discrepancies_json = [disc.model_dump(mode="json")]
        case.root_cause_summary = disc.explanation
        transition_case_state(
            db,
            case,
            "INVESTIGATING",
            step_name="LINK_MISSING_PO",
            message=disc.explanation,
            actor=actor,
            document_sha256=invoice.sha256_hash,
            duration_ms=int((time.perf_counter() - t0) * 1000),
        )
        db.commit()
        return case

    case.po_document_id = po_doc.id
    _link_case_doc(db, case.id, po_doc.id, "PO", link_conf, link_reason)

    # Ensure vendor_id & tier are resolved from invoice name, tax_id, or linked PO
    if not vendor:
        vendor = resolve_vendor(db, invoice.vendor_name_raw, invoice.vendor_tax_id_raw)
        if not vendor and po_doc.vendor_id:
            vendor = db.get(Vendor, po_doc.vendor_id)
        if not vendor:
            vendor = resolve_vendor(db, po_doc.vendor_name_raw, po_doc.vendor_tax_id_raw)
        if vendor:
            invoice.vendor_id = vendor.id
            case.vendor_id = vendor.id
            db.flush()

    manual_grn_links = db.scalars(
        select(CaseLinkedDocument).where(
            CaseLinkedDocument.case_id == case.id,
            CaseLinkedDocument.role == "GRN",
            CaseLinkedDocument.link_reason.like("Manual link%"),
        )
    ).all()
    manual_grns = [d for d in (db.get(Document, lk.document_id) for lk in manual_grn_links) if d is not None]
    grns_by_id = {g.id: g for g in get_po_grns(db, po_doc)}
    for mg in manual_grns:
        grns_by_id[mg.id] = mg
    grns = list(grns_by_id.values())
    for g in grns:
        _link_case_doc(db, case.id, g.id, "GRN", Decimal("1.000"), f"Matched GRN {g.doc_number} via {po_doc.doc_number}")

    credit_notes = get_po_credit_notes(db, po_doc)
    for cn in credit_notes:
        _link_case_doc(db, case.id, cn.id, "CREDIT_NOTE", Decimal("1.000"), f"Matched Credit Note {cn.doc_number}")

    transition_case_state(
        db,
        case,
        "LINKED",
        step_name="DOCUMENT_LINKED",
        message=f"Linked {invoice.doc_number} -> {po_doc.doc_number} ({link_method}) with {len(grns)} GRN(s) and {len(credit_notes)} Credit Note(s).",
        actor=actor,
        document_sha256=invoice.sha256_hash,
    )

    # Fraud & Duplicate Shield runs BEFORE mutating PO billing ledger
    fraud_discs, fraud_prevented = run_fraud_and_duplicate_checks(db, invoice, po_doc, vendor)
    critical_fraud = any(d.severity == "CRITICAL" for d in fraud_discs)
    has_duplicate_fraud = any(d.code == "NEAR_DUPLICATE_INVOICE" for d in fraud_discs)
    if critical_fraud and (has_duplicate_fraud or not grns):
        case.discrepancies_json = [d.model_dump(mode="json") for d in fraud_discs]
        case.fraud_prevented_amount = fraud_prevented
        case.net_payable_amount = Decimal("0.0000")
        case.discount_eligible_amount = Decimal("0.0000")
        case.discount_deadline = None
        case.annualized_yield_pct = None
        case.variance_amount = invoice.grand_total
        case.root_cause_summary = " | ".join(d.title for d in fraud_discs)
        void_gl_entry_for_case(db, case, reason="Critical fraud/duplicate hold")
        transition_case_state(
            db,
            case,
            "QUARANTINED",
            step_name="FRAUD_SHIELD_BLOCK",
            message=f"CRITICAL FRAUD/DUPLICATE BLOCK: {case.root_cause_summary}",
            actor=actor,
            payload={"fraud_prevented": str(fraud_prevented)},
            document_sha256=invoice.sha256_hash,
            duration_ms=int((time.perf_counter() - t0) * 1000),
        )
        _ensure_case_outbound_notification(
            db,
            case=case,
            invoice=invoice,
            po_doc=po_doc,
            vendor=vendor,
            discrepancies=fraud_discs,
            actor=actor,
        )
        db.commit()
        broadcast_roi_update(db)
        return case

    if not grns:
        disc = DiscrepancyItem(
            code="MISSING_GRN",
            severity="MEDIUM",
            title="Awaiting Warehouse Goods Receipt Note (GRN)",
            explanation=f"Linked to {po_doc.doc_number}, but no warehouse GRN has been received yet. Warehouse confirmation requested.",
            financial_impact=Decimal("0.0000"),
            po_bbox=_field_bbox(po_doc, "doc_number"),
            invoice_bbox=_field_bbox(invoice, "doc_number"),
            po_document_id=po_doc.id,
            invoice_document_id=invoice.id,
        )
        case.discrepancies_json = [disc.model_dump(mode="json")]
        case.root_cause_summary = disc.explanation
        create_warehouse_magic_link_and_notify(
            db,
            case=case,
            po_doc=po_doc,
            inv_doc=invoice,
        )
        transition_case_state(
            db,
            case,
            "INVESTIGATING",
            step_name="AWAITING_GRN",
            message=disc.explanation,
            actor=actor,
            document_sha256=invoice.sha256_hash,
            duration_ms=int((time.perf_counter() - t0) * 1000),
        )
        db.commit()
        return case

    transition_case_state(
        db,
        case,
        "MATCHING",
        step_name="THREE_WAY_MATCH_STARTED",
        message=f"Running semantic line alignment, UOM normalization, and Decimal math checks.",
        actor=actor,
        document_sha256=invoice.sha256_hash,
    )

    # Sync PO, GRNs, Credit Notes into Idempotent PoLineLedger
    ledger_by_po_line = _sync_po_grns_and_credits_into_ledger(db, po_doc, extra_grns=grns)
    po_product_lines = [ln for ln in po_doc.lines if not ln.is_surcharge]
    grn_product_lines = [ln for g in grns for ln in g.lines if not ln.is_surcharge]
    grn_doc_by_line_id = {ln.id: g.id for g in grns for ln in g.lines}

    active_policies = db.scalars(select(Policy).where(Policy.is_active.is_(True))).all()
    discrepancies: list[DiscrepancyItem] = list(fraud_discs)
    alignments: list[LineAlignmentItem] = []
    applied_policy_ids: set[int] = set()

    # 3A. Internal Invoice Math Check (Decimal only)
    inv_product_lines = [ln for ln in invoice.lines if not ln.is_surcharge]
    inv_surcharge_lines = [ln for ln in invoice.lines if ln.is_surcharge]
    calc_subtotal = Decimal("0.0000")
    for ln in inv_product_lines:
        expected_lt = (ln.quantity * ln.unit_price).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if abs(expected_lt - ln.line_total) > Decimal("0.02"):
            discrepancies.append(
                DiscrepancyItem(
                    code="MATH_ERROR",
                    severity="HIGH",
                    title=f"Line Math Mismatch on {ln.description}",
                    explanation=f"{ln.quantity} x ${ln.unit_price} = ${expected_lt:,.2f}, but printed line total is ${ln.line_total:,.2f}.",
                    financial_impact=abs(expected_lt - ln.line_total),
                    invoice_bbox=_bbox_from_json(ln.bbox_json),
                    invoice_document_id=invoice.id,
                )
            )
        calc_subtotal += ln.line_total

    if abs(calc_subtotal - invoice.subtotal) > Decimal("0.02"):
        discrepancies.append(
            DiscrepancyItem(
                code="MATH_ERROR",
                severity="HIGH",
                title="Invoice Subtotal Arithmetic Mismatch",
                explanation=f"Sum of product lines (${calc_subtotal:,.2f}) != printed subtotal (${invoice.subtotal:,.2f}).",
                financial_impact=abs(calc_subtotal - invoice.subtotal),
                invoice_bbox=_field_bbox(invoice, "subtotal"),
                invoice_document_id=invoice.id,
            )
        )

    expected_grand = invoice.subtotal + invoice.tax_amount + invoice.surcharge_total
    if abs(expected_grand - invoice.grand_total) > Decimal("0.02"):
        discrepancies.append(
            DiscrepancyItem(
                code="MATH_ERROR",
                severity="HIGH",
                title="Invoice Grand Total Arithmetic Mismatch",
                explanation=f"Subtotal + Tax + Surcharges (${expected_grand:,.2f}) != Grand Total (${invoice.grand_total:,.2f}).",
                financial_impact=abs(expected_grand - invoice.grand_total),
                invoice_bbox=_field_bbox(invoice, "grand_total"),
                invoice_document_id=invoice.id,
            )
        )

    tax_rate = (invoice.tax_amount / invoice.subtotal) if invoice.subtotal > Decimal("0") else Decimal("0")
    overbill_prevented = Decimal("0.0000")
    has_qty_overbill = False
    has_hard_quarantine = False
    max_price_pct = Decimal("0.00")
    max_qty_overbill = Decimal("0.0000")

    # 3B. Line-by-Line Semantic Alignment + Ledger Qty + Price Checks
    for inv_line in inv_product_lines:
        po_line, po_conf, po_reason = match_line_to_pool(inv_line, po_product_lines)
        grn_line, grn_conf, grn_reason = match_line_to_pool(inv_line, grn_product_lines)

        if not po_line:
            has_hard_quarantine = True
            discrepancies.append(
                DiscrepancyItem(
                    code="UNMATCHED_LINE_ITEM",
                    severity="HIGH",
                    title=f"Unmatched Invoice Line: {inv_line.description}",
                    explanation=f"Could not match '{inv_line.description}' to any line on {po_doc.doc_number}.",
                    financial_impact=inv_line.line_total,
                    invoice_bbox=_bbox_from_json(inv_line.bbox_json),
                    invoice_document_id=invoice.id,
                )
            )
            alignments.append(
                LineAlignmentItem(
                    inv_line_id=inv_line.id,
                    sku=inv_line.sku,
                    inv_description=inv_line.description,
                    alignment_confidence=Decimal("0.000"),
                    alignment_reasoning=po_reason,
                    billed_qty=inv_line.normalized_qty,
                    inv_unit_price=inv_line.normalized_unit_price,
                )
            )
            continue

        ledger = ledger_by_po_line[po_line.id]
        if critical_fraud:
            # Inspect read-only without mutating PO billing ledger on critical fraud holds
            effective_billed = (ledger.cumulative_billed_qty - ledger.cumulative_credited_qty) + inv_line.normalized_qty
        else:
            # Upsert THIS invoice's billed quantity idempotently and recompute ledger sums
            ledger = upsert_ledger_entry_and_recompute(
                db,
                ledger=ledger,
                document_id=invoice.id,
                entry_type="INVOICE_BILL",
                billed_qty=inv_line.normalized_qty,
            )
            effective_billed = ledger.cumulative_billed_qty - ledger.cumulative_credited_qty
        uom_note = (
            f"{inv_line.quantity} {inv_line.uom_raw} -> {inv_line.normalized_qty} {inv_line.normalized_uom} (@ ${inv_line.normalized_unit_price:,.2f}/unit)"
            if inv_line.pack_factor != Decimal("1")
            else None
        )

        alignments.append(
            LineAlignmentItem(
                po_line_id=po_line.id,
                grn_line_id=grn_line.id if grn_line else None,
                inv_line_id=inv_line.id,
                sku=po_line.sku or inv_line.sku,
                po_description=po_line.description,
                grn_description=grn_line.description if grn_line else None,
                inv_description=inv_line.description,
                alignment_confidence=min(po_conf, grn_conf) if grn_line else po_conf,
                alignment_reasoning=f"{po_reason} | {grn_reason}" if grn_line else po_reason,
                uom_conversion_note=uom_note,
                ordered_qty=ledger.ordered_qty,
                accepted_qty=ledger.cumulative_accepted_qty,
                rejected_qty=ledger.cumulative_rejected_qty,
                billed_qty=effective_billed,
                credited_qty=ledger.cumulative_credited_qty,
                po_unit_price=ledger.po_unit_price,
                inv_unit_price=inv_line.normalized_unit_price,
            )
        )

        # Quantity Rule: effective_billed <= cumulative_accepted_qty <= ordered_qty
        if effective_billed > ledger.cumulative_accepted_qty:
            has_qty_overbill = True
            overbill_qty = effective_billed - ledger.cumulative_accepted_qty
            max_qty_overbill = max(max_qty_overbill, overbill_qty)
            pretax_overbill = (overbill_qty * ledger.po_unit_price).quantize(Decimal("0.0001"))
            gross_overbill = (pretax_overbill * (Decimal("1") + tax_rate)).quantize(Decimal("0.0001"))
            overbill_prevented += gross_overbill

            code = "DAMAGED_GOODS_BILLED" if ledger.cumulative_rejected_qty > Decimal("0") else "QTY_OVERBILL"
            backorder_qty = max(Decimal("0"), ledger.ordered_qty - ledger.cumulative_received_qty)
            detail_parts = [
                f"Effective billed qty ({effective_billed:,.0f}) exceeds GRN accepted qty ({ledger.cumulative_accepted_qty:,.0f}) by {overbill_qty:,.0f} units (${gross_overbill:,.2f} incl. tax)."
            ]
            if ledger.cumulative_rejected_qty > Decimal("0"):
                detail_parts.append(
                    f"Includes {ledger.cumulative_rejected_qty:,.0f} rejected/damaged units noted on GRN ({grn_line.rejection_reason if grn_line else 'damaged'})."
                )
            if backorder_qty > Decimal("0"):
                detail_parts.append(f"{backorder_qty:,.0f} units remain unreceived on backorder.")

            discrepancies.append(
                DiscrepancyItem(
                    code=code,
                    severity="HIGH",
                    title=f"Quantity Overbill & Damaged-Goods Billing (+{overbill_qty:,.0f} units)" if ledger.cumulative_rejected_qty > 0 else f"Quantity Overbill (+{overbill_qty:,.0f} units)",
                    explanation=" ".join(detail_parts),
                    financial_impact=gross_overbill,
                    po_bbox=_bbox_from_json(po_line.bbox_json),
                    grn_bbox=_bbox_from_json(grn_line.bbox_json) if grn_line else None,
                    invoice_bbox=_bbox_from_json(inv_line.bbox_json),
                    po_document_id=po_doc.id,
                    grn_document_id=grn_doc_by_line_id.get(grn_line.id) if grn_line else grns[0].id,
                    invoice_document_id=invoice.id,
                    metadata={
                        "overbill_qty": str(overbill_qty),
                        "rejected_qty": str(ledger.cumulative_rejected_qty),
                        "backorder_qty": str(backorder_qty),
                        "po_line_id": po_line.id,
                    },
                )
            )

        # Unit Price Variance Check
        price_diff = abs(inv_line.normalized_unit_price - ledger.po_unit_price)
        if price_diff > Decimal("0.01"):
            pct = (
                ((price_diff / ledger.po_unit_price) * Decimal("100")).quantize(Decimal("0.01"))
                if ledger.po_unit_price > Decimal("0")
                else Decimal("100.00")
            )
            max_price_pct = max(max_price_pct, pct)
            line_var_amt = (price_diff * inv_line.normalized_qty).quantize(Decimal("0.0001"))
            ctx = {
                "vendor": {"tier": vendor.tier if vendor else "STANDARD", "code": vendor.vendor_code if vendor else ""},
                "variance": {"pct": pct, "abs_amount": line_var_amt},
            }
            action, matched_pols = evaluate_policies_for_scope(active_policies, "PRICE_VARIANCE", ctx)
            for p in matched_pols:
                applied_policy_ids.add(p.id)
            if action != "AUTO_APPROVE":
                has_hard_quarantine = True
                discrepancies.append(
                    DiscrepancyItem(
                        code="PRICE_VARIANCE",
                        severity="HIGH",
                        title=f"Unit Price Exceeds PO Tolerance ({pct}%)",
                        explanation=f"Invoice unit price ${inv_line.normalized_unit_price:,.2f} vs PO unit price ${ledger.po_unit_price:,.2f} (variance ${line_var_amt:,.2f}).",
                        financial_impact=line_var_amt,
                        po_bbox=_bbox_from_json(po_line.bbox_json),
                        grn_bbox=_bbox_from_json(grn_line.bbox_json) if grn_line else None,
                        invoice_bbox=_bbox_from_json(inv_line.bbox_json),
                        po_document_id=po_doc.id,
                        grn_document_id=grn_doc_by_line_id.get(grn_line.id) if grn_line else None,
                        invoice_document_id=invoice.id,
                    )
                )

    # 3C. Unplanned Ancillary Surcharges Evaluation against Active Policies
    for s_line in inv_surcharge_lines:
        if s_line.line_total <= Decimal("0"):
            continue
        cat = normalize_surcharge_category(s_line.surcharge_category, s_line.description)
        ctx = {
            "vendor": {"tier": vendor.tier if vendor else "STANDARD", "code": vendor.vendor_code if vendor else ""},
            "surcharge": {"category": cat, "amount": s_line.line_total, "description": s_line.description},
            "variance": {"abs_amount": s_line.line_total},
        }
        action, matched_pols = evaluate_policies_for_scope(active_policies, "SURCHARGE", ctx)
        for p in matched_pols:
            applied_policy_ids.add(p.id)

        if action != "AUTO_APPROVE":
            has_hard_quarantine = True
            winning_pol = matched_pols[0] if matched_pols else None
            if winning_pol and winning_pol.created_by != "system":
                discrepancies.append(
                    DiscrepancyItem(
                        code="POLICY_VIOLATION",
                        severity="HIGH",
                        title=f"Policy Violation: {winning_pol.name}",
                        explanation=(
                            f"Triggered active policy '{winning_pol.name}' ({winning_pol.natural_language_rule}) "
                            f"on '{s_line.description}' (${s_line.line_total:,.2f})."
                        ),
                        financial_impact=s_line.line_total,
                        po_bbox=_field_bbox(po_doc, "grand_total"),
                        invoice_bbox=_bbox_from_json(s_line.bbox_json),
                        po_document_id=po_doc.id,
                        invoice_document_id=invoice.id,
                        metadata={
                            "policy_id": winning_pol.id,
                            "policy_name": winning_pol.name,
                            "category": cat,
                            "amount": str(s_line.line_total),
                        },
                    )
                )
            else:
                discrepancies.append(
                    DiscrepancyItem(
                        code="UNPLANNED_SURCHARGE",
                        severity="MEDIUM",
                        title=f"Unplanned {cat.title()} Surcharge (${s_line.line_total:,.2f})",
                        explanation=(
                            f"Invoice includes unplanned '{s_line.description}' (${s_line.line_total:,.2f}) absent on {po_doc.doc_number}. "
                            f"Held by active surcharge policy."
                        ),
                        financial_impact=s_line.line_total,
                        po_bbox=_field_bbox(po_doc, "grand_total"),
                        invoice_bbox=_bbox_from_json(s_line.bbox_json),
                        po_document_id=po_doc.id,
                        invoice_document_id=invoice.id,
                        metadata={"category": cat, "amount": str(s_line.line_total)},
                    )
                )
        else:
            record_audit_event(
                db,
                step_name="SURCHARGE_POLICY_PASSED",
                message=f"Surcharge '{s_line.description}' (${s_line.line_total:,.2f}) auto-approved by policy '{matched_pols[0].name}'.",
                case_id=case.id,
                case_number=case.case_number,
                document_id=invoice.id,
                actor="POLICY_ENGINE",
                document_sha256=invoice.sha256_hash,
            )

    # 3D. Always run Global Policy Evaluation (INVOICE_TOTAL, TOTAL_VARIANCE, QTY_VARIANCE)
    # even on clean 0-discrepancy invoices so stricter rules can hold or demote cases.
    credit_total_preview = sum((abs(cn.grand_total) for cn in credit_notes), Decimal("0.0000"))
    effective_invoice_total = max(Decimal("0.0000"), invoice.grand_total - credit_total_preview)
    pre_policy_variance = sum((d.financial_impact for d in discrepancies), Decimal("0.0000"))
    global_ctx = {
        "vendor": {
            "tier": vendor.tier if vendor else "STANDARD",
            "code": vendor.vendor_code if vendor else "",
            "risk_score": vendor.risk_score if vendor else Decimal("0"),
        },
        "invoice": {
            "grand_total": effective_invoice_total if credit_total_preview > Decimal("0") else invoice.grand_total,
            "subtotal": invoice.subtotal,
            "tax_amount": invoice.tax_amount,
            "surcharge_total": max(Decimal("0.0000"), invoice.surcharge_total - credit_total_preview),
        },
        "variance": {
            "abs_amount": max(Decimal("0.0000"), pre_policy_variance - credit_total_preview),
            "pct": max_price_pct,
        },
        "qty": {
            "variance_abs": max_qty_overbill,
        },
    }
    for scope_name in ("INVOICE_TOTAL", "TOTAL_VARIANCE", "QTY_VARIANCE"):
        g_action, g_matched = evaluate_policies_for_scope(active_policies, scope_name, global_ctx)
        if g_action in ("QUARANTINE", "REQUIRE_CFO_APPROVAL") and g_matched:
            pol = g_matched[0]
            # Avoid cluttering/double-counting system baseline CFO gate when line-level discrepancy already exists
            if pol.created_by == "system" and discrepancies:
                continue
            applied_policy_ids.add(pol.id)
            has_hard_quarantine = True
            impact = (
                effective_invoice_total
                if scope_name == "INVOICE_TOTAL" and pre_policy_variance == Decimal("0")
                else Decimal("0.0000")
            )
            discrepancies.append(
                DiscrepancyItem(
                    code="POLICY_VIOLATION",
                    severity="HIGH",
                    title=f"Policy Violation: {pol.name}",
                    explanation=f"Triggered active policy '{pol.name}': {pol.natural_language_rule}",
                    financial_impact=impact,
                    po_bbox=_field_bbox(po_doc, "grand_total"),
                    invoice_bbox=_field_bbox(invoice, "grand_total"),
                    po_document_id=po_doc.id,
                    invoice_document_id=invoice.id,
                    metadata={
                        "policy_id": pol.id,
                        "policy_name": pol.name,
                        "scope": scope_name,
                        "rule": pol.natural_language_rule,
                    },
                )
            )

    # Calculate totals & Credit Note adjustments
    credit_total = credit_total_preview
    net_payable = max(Decimal("0.0000"), invoice.grand_total - credit_total)

    # If inbound Credit Note(s) completely cover non-quantity financial discrepancies (e.g. surcharge,
    # price variance, math error, policy surcharge hold) AND there is NO critical fraud lock, resolve cleanly.
    if credit_total > Decimal("0") and not critical_fraud and not has_qty_overbill and discrepancies:
        offsettable_codes = {
            "UNPLANNED_SURCHARGE",
            "PRICE_VARIANCE",
            "MATH_ERROR",
            "POLICY_VIOLATION",
            "VENDOR_DISPUTED_CLAIM",
        }
        offsettable_discs = [d for d in discrepancies if d.code in offsettable_codes]
        non_offsettable = [d for d in discrepancies if d.code not in offsettable_codes]
        offsettable_sum = sum((d.financial_impact for d in offsettable_discs), Decimal("0.0000"))
        if not non_offsettable and offsettable_discs and (offsettable_sum - credit_total) <= Decimal("0.02"):
            discrepancies = []
            has_hard_quarantine = False

    case.original_billed_total = invoice.grand_total
    case.credit_adjusted_total = credit_total
    case.net_payable_amount = net_payable
    case.overbill_prevented_amount = overbill_prevented
    case.fraud_prevented_amount = fraud_prevented
    case.variance_amount = sum((d.financial_impact for d in discrepancies), Decimal("0.0000"))
    case.discrepancies_json = [d.model_dump(mode="json") for d in discrepancies]
    case.line_alignments_json = [a.model_dump(mode="json") for a in alignments]
    case.applied_policy_ids = sorted(applied_policy_ids)

    disc_amt, disc_deadline, ann_yield = compute_early_payment_metrics(
        invoice.payment_terms or po_doc.payment_terms,
        invoice.issue_date,
        net_payable,
    )
    case.discount_eligible_amount = disc_amt
    case.discount_deadline = disc_deadline
    case.annualized_yield_pct = ann_yield

    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    if critical_fraud:
        case.net_payable_amount = Decimal("0.0000")
        case.discount_eligible_amount = Decimal("0.0000")
        case.discount_deadline = None
        case.annualized_yield_pct = None
        case.root_cause_summary = " | ".join(d.title for d in discrepancies)
        void_gl_entry_for_case(db, case, reason=case.root_cause_summary)
        transition_case_state(
            db,
            case,
            "QUARANTINED",
            step_name="FRAUD_SHIELD_BLOCK",
            message=f"CRITICAL FRAUD BLOCK: {case.root_cause_summary}",
            actor=actor,
            payload={"fraud_prevented": str(fraud_prevented)},
            document_sha256=invoice.sha256_hash,
            duration_ms=elapsed_ms,
        )
        _ensure_case_outbound_notification(
            db,
            case=case,
            invoice=invoice,
            po_doc=po_doc,
            vendor=vendor,
            discrepancies=discrepancies,
            actor=actor,
        )
    elif has_qty_overbill:
        case.discount_eligible_amount = Decimal("0.0000")
        case.discount_deadline = None
        case.annualized_yield_pct = None
        case.root_cause_summary = " | ".join(d.title for d in discrepancies)
        void_gl_entry_for_case(db, case, reason=case.root_cause_summary)
        transition_case_state(
            db,
            case,
            "DISPUTED",
            step_name="DISPUTE_DISPATCHED",
            message=f"Disputed {invoice.doc_number}: {case.root_cause_summary}. Vendor Credit Note request sent.",
            actor=actor,
            payload={"overbill_prevented": str(overbill_prevented)},
            document_sha256=invoice.sha256_hash,
            duration_ms=elapsed_ms,
        )
        _ensure_case_outbound_notification(
            db,
            case=case,
            invoice=invoice,
            po_doc=po_doc,
            vendor=vendor,
            discrepancies=discrepancies,
            actor=actor,
        )
    elif has_hard_quarantine or discrepancies:
        case.discount_eligible_amount = Decimal("0.0000")
        case.discount_deadline = None
        case.annualized_yield_pct = None
        case.root_cause_summary = " | ".join(d.title for d in discrepancies)
        void_gl_entry_for_case(db, case, reason=case.root_cause_summary)
        transition_case_state(
            db,
            case,
            "QUARANTINED",
            step_name="CASE_QUARANTINED",
            message=f"Quarantined {invoice.doc_number}: {case.root_cause_summary}",
            actor=actor,
            payload={"variance": str(case.variance_amount)},
            document_sha256=invoice.sha256_hash,
            duration_ms=elapsed_ms,
        )
        _ensure_case_outbound_notification(
            db,
            case=case,
            invoice=invoice,
            po_doc=po_doc,
            vendor=vendor,
            discrepancies=discrepancies,
            actor=actor,
        )
    else:
        if grns:
            open_wh_msgs = db.scalars(
                select(InboxMessage).where(
                    InboxMessage.case_id == case.id,
                    InboxMessage.recipient_type == "WAREHOUSE",
                    InboxMessage.direction == "OUTBOUND",
                    InboxMessage.status == "SENT",
                )
            ).all()
            for wm in open_wh_msgs:
                wm.status = "REPLIED"
        if credit_notes and case.status in ("DISPUTED", "QUARANTINED", "MATCHING"):
            case.root_cause_summary = (
                f"Resolved via Credit Note(s) ({', '.join(c.doc_number for c in credit_notes)}): "
                f"net payable adjusted from ${invoice.grand_total:,.2f} to ${net_payable:,.2f}."
            )
            transition_case_state(
                db,
                case,
                "RESOLVED",
                step_name="DISPUTE_RESOLVED",
                message=case.root_cause_summary,
                actor=actor,
                document_sha256=invoice.sha256_hash,
            )
        else:
            case.root_cause_summary = "All 3-way quantities, unit prices, math, and policy checks passed."

        transition_case_state(
            db,
            case,
            "AUTO_APPROVED",
            step_name="AUTO_APPROVED_READY",
            message=f"Auto-approved {invoice.doc_number} for net payable ${net_payable:,.2f}.",
            actor=actor,
            payload={"net_payable": str(net_payable), "discount_eligible": str(disc_amt)},
            document_sha256=invoice.sha256_hash,
            duration_ms=elapsed_ms,
        )
        upsert_gl_entry_for_case(db, case)

    db.commit()
    broadcast_roi_update(db)
    event_bus.publish(
        "case_updated",
        {
            "id": case.id,
            "case_id": case.id,
            "case_number": case.case_number,
            "to_state": case.status,
            "step_name": "RECONCILIATION_UPDATED",
            "actor": actor,
            "message": f"{case.case_number} reconciled -> {case.status}",
        },
    )
    return case


def trigger_reconciliation_for_document(db: Session, doc: Document, *, actor: str = "BOT") -> list[ReconciliationCase]:
    """Out-of-order-safe pipeline dispatcher for any newly ingested PO, GRN, Invoice, or Credit Note."""
    cases: list[ReconciliationCase] = []

    if doc.doc_type == "PO":
        _sync_po_grns_and_credits_into_ledger(db, doc)
        db.commit()
        record_audit_event(
            db,
            step_name="PO_LEDGER_INITIALIZED",
            message=f"Initialized N-to-M running ledger for {doc.doc_number} ({len(doc.lines)} lines).",
            document_id=doc.id,
            actor=actor,
            document_sha256=doc.sha256_hash,
        )
        # Retro-link & re-evaluate any open INVESTIGATING or UNLINKED cases
        open_cases = db.scalars(
            select(ReconciliationCase).where(
                (ReconciliationCase.status == "INVESTIGATING")
                | (ReconciliationCase.po_document_id.is_(None))
            )
        ).all()
        for c in open_cases:
            inv = db.get(Document, c.invoice_document_id)
            if inv:
                cases.append(reconcile_invoice_case(db, inv, actor=actor))

    elif doc.doc_type == "GRN":
        po_doc, _, _, _ = find_matching_po(db, doc)
        if po_doc:
            _sync_po_grns_and_credits_into_ledger(db, po_doc)
            db.commit()
            record_audit_event(
                db,
                step_name="GRN_LEDGER_UPDATED",
                message=f"Updated PO ledger for {po_doc.doc_number} from {doc.doc_number}.",
                document_id=doc.id,
                actor=actor,
                document_sha256=doc.sha256_hash,
            )
            open_cases = db.scalars(
                select(ReconciliationCase).where(
                    (
                        (ReconciliationCase.po_document_id == po_doc.id)
                        | (ReconciliationCase.po_document_id.is_(None))
                    ),
                    ReconciliationCase.status.in_(["INVESTIGATING", "DISPUTED", "QUARANTINED"]),
                )
            ).all()
            for c in open_cases:
                inv = db.get(Document, c.invoice_document_id)
                if inv:
                    cases.append(reconcile_invoice_case(db, inv, actor=actor))

    elif doc.doc_type == "INVOICE":
        cases.append(reconcile_invoice_case(db, doc, actor=actor))

    elif doc.doc_type == "CREDIT_NOTE":
        po_doc, _, _, _ = find_matching_po(db, doc)
        if po_doc:
            _sync_po_grns_and_credits_into_ledger(db, po_doc)
            db.commit()
            open_cases = db.scalars(
                select(ReconciliationCase).where(
                    ReconciliationCase.po_document_id == po_doc.id,
                    ReconciliationCase.status.in_(["DISPUTED", "QUARANTINED", "INVESTIGATING"]),
                )
            ).all()
            for c in open_cases:
                inv = db.get(Document, c.invoice_document_id)
                if inv:
                    cases.append(reconcile_invoice_case(db, inv, actor=actor))

    db.commit()
    return cases
