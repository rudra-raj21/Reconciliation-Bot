from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Document, InboxMessage, PoLineLedger, ReconciliationCase, Vendor
from app.services.doc_linker import normalize_ref
from app.services.email_transport import ensure_case_subject_tag, send_case_email
from app.services.erp_ledger import broadcast_roi_update, upsert_gl_entry_for_case
from app.services.idp_extractor import register_mock_fixture
from app.services.ingestion import compute_sha256, ingest_bytes_and_reconcile
from app.services.state_machine import event_bus, record_audit_event, transition_case_state
from synthetic_gen.generator import _build_extracted_payload
from synthetic_gen.pdf_templates import render_commercial_pdf


def create_or_get_dispute_message(db: Session, case: ReconciliationCase) -> InboxMessage:
    existing = db.scalar(
        select(InboxMessage).where(
            InboxMessage.case_id == case.id,
            InboxMessage.recipient_type == "VENDOR",
            InboxMessage.direction == "OUTBOUND",
        )
    )
    if existing:
        return existing

    inv = db.get(Document, case.invoice_document_id)
    po = db.get(Document, case.po_document_id) if case.po_document_id else None
    vendor = db.get(Vendor, case.vendor_id) if case.vendor_id else None
    vname = vendor.name if vendor else (inv.vendor_name_raw if inv else "Vendor")
    email_addr = f"billing@{normalize_ref(vname).lower()[:12]}.com"

    return send_case_email(
        db,
        case=case,
        recipient_type="VENDOR",
        recipient_address=email_addr,
        subject=f"Credit Note Request: {inv.doc_number if inv else case.case_number} / {po.doc_number if po else 'PO'}",
        body=(
            f"Dear {vname} Billing Team,\n\n"
            f"Our automated 3-way reconciliation of {inv.doc_number if inv else case.case_number} "
            f"identified a discrepancy: {case.root_cause_summary}.\n\n"
            f"Please issue a Credit Note for ${case.overbill_prevented_amount or case.variance_amount:,.2f} "
            "to release payment for accepted goods."
        ),
        citations=case.discrepancies_json or [],
        auto_tiered=False,
        actor="HUMAN",
    )


def simulate_vendor_credit_note_reply(
    db: Session,
    case: ReconciliationCase,
    *,
    note: str | None = None,
    credit_note_number: str | None = None,
) -> dict[str, Any]:
    """Generate a real Credit Note PDF for disputed units/amount, ingest it, and auto-resolve the case."""
    if case.status not in ("DISPUTED", "QUARANTINED"):
        raise ValueError(
            f"Case {case.case_number} is in state {case.status}; Credit Note simulation requires DISPUTED or QUARANTINED."
        )

    outbound = create_or_get_dispute_message(db, case)
    inv = db.get(Document, case.invoice_document_id)
    po = db.get(Document, case.po_document_id) if case.po_document_id else None
    vendor = db.get(Vendor, case.vendor_id) if case.vendor_id else None
    if not inv or not po:
        raise ValueError("Case must be linked to both an Invoice and a PO to simulate a Credit Note.")

    # Compute exact disputed lines from PO ledger
    ledgers = db.scalars(select(PoLineLedger).where(PoLineLedger.po_document_id == po.id)).all()
    cn_lines: list[dict[str, Any]] = []
    cn_subtotal = Decimal("0.0000")

    for idx, lg in enumerate(ledgers, start=1):
        effective_billed = lg.cumulative_billed_qty - lg.cumulative_credited_qty
        over_qty = effective_billed - lg.cumulative_accepted_qty
        if over_qty > Decimal("0"):
            line_amt = (over_qty * lg.po_unit_price).quantize(Decimal("0.01"))
            cn_subtotal += line_amt
            po_line_desc = next((ln.description for ln in po.lines if ln.id == lg.po_line_id), lg.sku or "Item")
            cn_lines.append(
                {
                    "line_id": f"CN-L{idx}",
                    "sku": lg.sku,
                    "description": f"Credit: {po_line_desc}",
                    "quantity": f"{over_qty.quantize(Decimal('1'))}",
                    "uom": "UNIT",
                    "unit_price": f"{lg.po_unit_price.quantize(Decimal('0.01'))}",
                    "line_total": f"{line_amt:.2f}",
                }
            )

    # Fallback if discrepancy was non-quantity variance (e.g., surcharge/price)
    if not cn_lines:
        adj_amt = max(case.overbill_prevented_amount, case.variance_amount, Decimal("1.00")).quantize(Decimal("0.01"))
        cn_subtotal = adj_amt
        cn_lines.append(
            {
                "line_id": "CN-L1",
                "sku": "ADJ-CREDIT",
                "description": f"Billing Variance Adjustment ({inv.doc_number})",
                "quantity": "1",
                "uom": "UNIT",
                "unit_price": f"{adj_amt:.2f}",
                "line_total": f"{adj_amt:.2f}",
            }
        )
        tax_amt = Decimal("0.00")
    else:
        tax_rate = (inv.tax_amount / inv.subtotal) if inv.subtotal > Decimal("0") else Decimal("0")
        tax_amt = (cn_subtotal * tax_rate).quantize(Decimal("0.01"))

    grand_tot = (cn_subtotal + tax_amt).quantize(Decimal("0.01"))
    cn_num = credit_note_number or f"CN-{inv.doc_number}"
    today_str = date.today().isoformat()

    spec: dict[str, Any] = {
        "doc_type": "CREDIT_NOTE",
        "doc_number": cn_num,
        "po_number": po.doc_number,
        "reference_invoice": inv.doc_number,
        "vendor_name": vendor.name if vendor else inv.vendor_name_raw,
        "vendor_tax_id": vendor.tax_id if vendor else inv.vendor_tax_id_raw,
        "vendor_bank_account": vendor.bank_account_number if vendor else inv.vendor_bank_account_raw,
        "issue_date": today_str,
        "due_date": today_str,
        "payment_terms": inv.payment_terms or "Immediate Adjustment",
        "subtotal": f"{cn_subtotal:.2f}",
        "tax_amount": f"{tax_amt:.2f}",
        "surcharge_total": "0.00",
        "grand_total": f"{grand_tot:.2f}",
        "line_items": cn_lines,
        "notes": note or f"Issued in response to AP dispute on {inv.doc_number} ({po.doc_number}).",
    }

    cn_pdf_path = Path(settings.generated_dir) / "credit_notes" / f"{cn_num}.pdf"
    bboxes = render_commercial_pdf(cn_pdf_path, spec)
    pdf_bytes = cn_pdf_path.read_bytes()
    sha = compute_sha256(pdf_bytes)
    extracted_gt = _build_extracted_payload(spec, bboxes)
    register_mock_fixture(sha, extracted_gt)

    record_audit_event(
        db,
        step_name="VENDOR_CREDIT_NOTE_RECEIVED",
        message=f"Vendor replied in Resolution Inbox with Credit Note PDF {cn_num} (-${grand_tot:,.2f}).",
        case_id=case.id,
        case_number=case.case_number,
        actor="BOT",
        document_sha256=sha,
    )

    cn_doc, updated_cases = ingest_bytes_and_reconcile(
        db,
        file_bytes=pdf_bytes,
        filename=cn_pdf_path.name,
        mime_type="application/pdf",
        ingestion_channel="EMAIL",
        scenario_tag=case.scenario_tag,
        existing_file_path=cn_pdf_path,
    )

    outbound.status = "REPLIED"
    if outbound.approval_status == "PENDING_APPROVAL":
        outbound.approval_status = "APPROVED_SENT"
    inbound = InboxMessage(
        case_id=case.id,
        channel="EMAIL",
        direction="INBOUND",
        recipient_type="VENDOR",
        recipient_address=outbound.recipient_address,
        subject=ensure_case_subject_tag(f"Re: {outbound.subject} — Attached {cn_num}.pdf", case.case_number),
        body=(
            f"Hello AP Team,\n\n"
            f"Apologies for the billing discrepancy on {inv.doc_number}. "
            f"Please find attached Credit Note {cn_num} for ${grand_tot:,.2f} adjusting the invoice to accepted quantities.\n\n"
            f"Regards,\n{spec['vendor_name']} Billing"
        ),
        citations_json=[{"credit_note_number": cn_num, "amount": str(grand_tot)}],
        attachment_document_id=cn_doc.id,
        status="REPLIED",
        approval_status="AUTO_SENT",
        delivery_mode="SIMULATED",
        in_reply_to_header=outbound.message_id_header,
        detected_intent="CREDIT_NOTE_PROMISED",
        intent_confidence=Decimal("1.000"),
        intent_summary=f"Credit Note {cn_num} (-${grand_tot:,.2f}) received and reconciled automatically.",
    )
    db.add(inbound)
    db.flush()

    refreshed_case = db.get(ReconciliationCase, case.id) or (updated_cases[0] if updated_cases else case)
    if refreshed_case.status == "AUTO_APPROVED":
        upsert_gl_entry_for_case(db, refreshed_case)
    db.commit()
    broadcast_roi_update(db)

    event_bus.publish(
        "inbox_message",
        {
            "id": inbound.id,
            "case_id": case.id,
            "direction": "INBOUND",
            "subject": inbound.subject,
            "attachment_document_id": cn_doc.id,
        },
    )

    return {
        "case_id": refreshed_case.id,
        "case_number": refreshed_case.case_number,
        "status": refreshed_case.status,
        "credit_note_document_id": cn_doc.id,
        "credit_note_number": cn_num,
        "credit_amount": str(grand_tot),
        "net_payable_amount": str(refreshed_case.net_payable_amount),
    }


def apply_human_override(db: Session, case: ReconciliationCase, reason: str, approver: str) -> ReconciliationCase:
    case.override_reason = f"{approver}: {reason}"
    transition_case_state(
        db,
        case,
        "AUTO_APPROVED",
        step_name="HUMAN_OVERRIDE_APPROVED",
        message=f"Human override by {approver}: {reason}",
        actor="HUMAN",
        payload={"reason": reason, "approver": approver},
    )
    upsert_gl_entry_for_case(db, case)
    db.commit()
    broadcast_roi_update(db)
    return case


def apply_human_reject(db: Session, case: ReconciliationCase, reason: str, reviewer: str) -> ReconciliationCase:
    case.override_reason = f"REJECTED by {reviewer}: {reason}"
    case.net_payable_amount = Decimal("0.0000")
    transition_case_state(
        db,
        case,
        "REJECTED",
        step_name="HUMAN_REJECTED",
        message=f"Invoice rejected by {reviewer}: {reason}",
        actor="HUMAN",
        payload={"reason": reason, "reviewer": reviewer},
    )
    db.commit()
    broadcast_roi_update(db)
    return case
