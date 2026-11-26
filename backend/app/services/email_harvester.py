import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Document, ProcessedEmail, ReconciliationCase
from app.services.erp_ledger import broadcast_roi_update
from app.services.idp_extractor import register_mock_fixture
from app.services.ingestion import (
    _DOC_DEPENDENCY_ORDER,
    _cases_for_document,
    compute_sha256,
    extract_and_persist_document,
)
from app.services.reconciliation_engine import trigger_reconciliation_for_document
from app.services.state_machine import event_bus, record_audit_event
from synthetic_gen.generator import _build_extracted_payload
from synthetic_gen.pdf_templates import render_commercial_pdf


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def harvest_document_emails(
    db: Session,
    email_items: list[dict[str, Any]],
    *,
    ingestion_channel: str = "EMAIL_AUTO",
) -> dict[str, Any]:
    """Harvest attachments from 1 or multiple separate emails, sort PO -> GRN -> INVOICE -> CREDIT_NOTE, and reconcile."""
    extracted_entries: list[dict[str, Any]] = []
    email_records_meta: dict[str, dict[str, Any]] = {}
    skipped_duplicates = 0

    # Stage 1: Deduplicate emails & extract all attachments across all fetched emails
    for item in email_items:
        msg_id = str(item.get("message_id") or "").strip()
        if not msg_id:
            continue
        existing = db.scalar(select(ProcessedEmail).where(ProcessedEmail.message_id == msg_id))
        if existing:
            skipped_duplicates += 1
            continue

        sender = str(item.get("sender") or "unknown@sender")
        subject = str(item.get("subject") or "(No Subject)")
        received_at = item.get("received_at") or _utcnow()
        imap_uid = item.get("imap_uid")
        attachments = item.get("attachments") or []

        email_records_meta[msg_id] = {
            "message_id": msg_id,
            "imap_uid": str(imap_uid) if imap_uid is not None else None,
            "sender": sender,
            "subject": subject,
            "received_at": received_at,
            "attachment_count": len(attachments),
            "docs": [],
            "case_numbers": set(),
            "errors": [],
        }

        for att in attachments:
            raw_bytes: bytes = att["bytes"]
            filename = str(att.get("filename") or "attachment.pdf")
            mime_type = att.get("mime_type")
            try:
                doc, is_dup = extract_and_persist_document(
                    db,
                    file_bytes=raw_bytes,
                    filename=filename,
                    mime_type=mime_type,
                    ingestion_channel=ingestion_channel,
                )
                payload = dict(doc.extraction_payload or {})
                if "email_metadata" not in payload:
                    payload["email_metadata"] = {
                        "sender": sender,
                        "subject": subject,
                        "received_at": received_at.isoformat() if isinstance(received_at, datetime) else str(received_at),
                        "message_id": msg_id,
                    }
                    doc.extraction_payload = payload
                    db.flush()

                extracted_entries.append(
                    {
                        "message_id": msg_id,
                        "filename": filename,
                        "doc": doc,
                        "duplicate": is_dup,
                        "sender": sender,
                        "subject": subject,
                    }
                )
            except Exception as exc:
                email_records_meta[msg_id]["errors"].append(f"{filename}: {exc}")

    # Stage 2: Sort ALL extracted items across ALL emails in strict dependency order
    extracted_entries.sort(
        key=lambda e: _DOC_DEPENDENCY_ORDER.get(e["doc"].doc_type, 99)
    )

    reconciled_cases_by_id: dict[int, ReconciliationCase] = {}
    harvested_results: list[dict[str, Any]] = []

    # Stage 3: Trigger 3-way reconciliation & retro-linking in dependency order
    for entry in extracted_entries:
        doc: Document = entry["doc"]
        msg_id: str = entry["message_id"]
        cases = trigger_reconciliation_for_document(db, doc, actor="BOT")
        if not cases:
            cases = _cases_for_document(db, doc)

        case_nums: list[str] = []
        primary_case_id: int | None = None
        primary_case_status: str | None = None
        for c in cases:
            reconciled_cases_by_id[c.id] = c
            case_nums.append(c.case_number)
            email_records_meta[msg_id]["case_numbers"].add(c.case_number)
            primary_case_id = c.id
            primary_case_status = c.status

        doc_summary = {
            "document_id": doc.id,
            "filename": entry["filename"],
            "doc_type": doc.doc_type,
            "doc_number": doc.doc_number,
            "po_number": doc.po_number_ref,
            "vendor_name": doc.vendor_name_raw,
            "ingestion_channel": doc.ingestion_channel,
            "duplicate": entry["duplicate"],
            "case_id": primary_case_id,
            "case_number": case_nums[0] if case_nums else None,
            "case_status": primary_case_status,
        }
        email_records_meta[msg_id]["docs"].append(doc_summary)
        harvested_results.append({**doc_summary, "sender": entry["sender"], "subject": entry["subject"]})

    # Stage 4: Persist ProcessedEmail audit rows
    saved_emails: list[ProcessedEmail] = []
    for msg_id, meta in email_records_meta.items():
        status = "ERROR" if (meta["errors"] and not meta["docs"]) else "PROCESSED"
        err_msg = "; ".join(meta["errors"]) if meta["errors"] else None
        pe = ProcessedEmail(
            message_id=msg_id,
            imap_uid=meta["imap_uid"],
            sender=meta["sender"],
            subject=meta["subject"],
            received_at=meta["received_at"],
            route_type="DOCUMENT_HARVEST",
            attachment_count=meta["attachment_count"],
            linked_case_numbers_json=sorted(meta["case_numbers"]),
            harvested_docs_json=meta["docs"],
            processing_status=status,
            error_message=err_msg,
        )
        db.add(pe)
        saved_emails.append(pe)

    if harvested_results or saved_emails:
        record_audit_event(
            db,
            step_name="EMAIL_BATCH_HARVESTED",
            message=(
                f"Harvested {len(saved_emails)} email(s) -> {len(harvested_results)} document(s) "
                f"(sorted PO → GRN → INVOICE → CREDIT_NOTE), updating {len(reconciled_cases_by_id)} case(s)."
            ),
            actor="BOT",
            payload={
                "email_count": len(saved_emails),
                "document_count": len(harvested_results),
                "cases": [c.case_number for c in reconciled_cases_by_id.values()],
            },
        )
    db.commit()

    if reconciled_cases_by_id:
        broadcast_roi_update(db)
        for c in reconciled_cases_by_id.values():
            event_bus.publish(
                "case_updated",
                {
                    "id": c.id,
                    "case_id": c.id,
                    "case_number": c.case_number,
                    "to_state": c.status,
                    "step_name": "EMAIL_AUTO_RECONCILED",
                    "actor": "BOT",
                    "message": f"Autonomous Email Harvest reconciled {c.case_number} -> {c.status}",
                },
            )
    if saved_emails:
        event_bus.publish(
            "inbox_message",
            {
                "harvested_emails": len(saved_emails),
                "harvested_docs": len(harvested_results),
            },
        )

    return {
        "harvested_email_count": len(saved_emails),
        "skipped_duplicate_emails": skipped_duplicates,
        "documents": harvested_results,
        "cases": [
            {
                "id": c.id,
                "case_number": c.case_number,
                "status": c.status,
                "net_payable_amount": str(c.net_payable_amount),
            }
            for c in reconciled_cases_by_id.values()
        ],
    }


def simulate_multi_email_batch(db: Session) -> dict[str, Any]:
    """Simulate 3 separate emails (Supplier INV, Warehouse GRN, Procurement PO) arriving in reverse order."""
    batch_code = uuid.uuid4().hex[:5].upper()
    out_dir = Path(settings.generated_dir) / "email_sim"
    out_dir.mkdir(parents=True, exist_ok=True)

    po_num = f"PO-MAIL-{batch_code}"
    grn_num = f"GRN-MAIL-{batch_code}"
    inv_num = f"INV-MAIL-{batch_code}"

    po_spec = {
        "doc_type": "PO",
        "doc_number": po_num,
        "po_number": po_num,
        "vendor_name": "Precision Fluidics Corp.",
        "vendor_tax_id": "77-1940281",
        "vendor_bank_account": "US42-PREF-7721-0018",
        "issue_date": "2026-11-18",
        "due_date": "2026-12-18",
        "payment_terms": "2/10 Net 30",
        "subtotal": "3000.00",
        "tax_amount": "240.00",
        "surcharge_total": "0.00",
        "grand_total": "3240.00",
        "line_items": [
            {
                "line_id": "L1",
                "sku": "PF-REG-300",
                "description": "High-Flow Electronic Pressure Regulator",
                "quantity": "15",
                "uom": "UNIT",
                "unit_price": "200.00",
                "line_total": "3000.00",
            }
        ],
        "notes": "Autonomous Email Harvest Test PO.",
    }
    grn_spec = {
        "doc_type": "GRN",
        "doc_number": grn_num,
        "po_number": po_num,
        "vendor_name": "Precision Fluidics Corp.",
        "issue_date": "2026-11-19",
        "payment_terms": "2/10 Net 30",
        "subtotal": "3000.00",
        "tax_amount": "0.00",
        "surcharge_total": "0.00",
        "grand_total": "3000.00",
        "line_items": [
            {
                "line_id": "L1",
                "sku": "PF-REG-300",
                "description": "High-Flow Electronic Pressure Regulator",
                "quantity": "15",
                "accepted_quantity": "15",
                "rejected_quantity": "0",
                "uom": "UNIT",
                "unit_price": "200.00",
                "line_total": "3000.00",
            }
        ],
        "notes": "Warehouse confirmed 15 units intact.",
    }
    inv_spec = {
        "doc_type": "INVOICE",
        "doc_number": inv_num,
        "po_number": po_num,
        "vendor_name": "Precision Fluidics Corp.",
        "vendor_tax_id": "77-1940281",
        "vendor_bank_account": "US42-PREF-7721-0018",
        "issue_date": "2026-11-20",
        "due_date": "2026-12-20",
        "payment_terms": "2/10 Net 30",
        "subtotal": "3000.00",
        "tax_amount": "240.00",
        "surcharge_total": "0.00",
        "grand_total": "3240.00",
        "line_items": [
            {
                "line_id": "L1",
                "sku": "PF-REG-300",
                "description": "High-Flow Electronic Pressure Regulator",
                "quantity": "15",
                "uom": "UNIT",
                "unit_price": "200.00",
                "line_total": "3000.00",
            }
        ],
        "notes": "2/10 Net 30 early-payment discount eligible.",
    }

    rendered: dict[str, tuple[bytes, str]] = {}
    for key, spec in (("PO", po_spec), ("GRN", grn_spec), ("INVOICE", inv_spec)):
        fpath = out_dir / f"{spec['doc_number']}.pdf"
        bboxes = render_commercial_pdf(fpath, spec)
        raw = fpath.read_bytes()
        sha = compute_sha256(raw)
        register_mock_fixture(sha, _build_extracted_payload(spec, bboxes))
        rendered[key] = (raw, fpath.name)

    now = _utcnow()
    # Feed 3 separate emails in REVERSE order (INVOICE -> GRN -> PO) to verify cross-email dependency sorting
    email_batch = [
        {
            "message_id": f"sim-inv-{batch_code}@precisionfluidics.com",
            "sender": "billing@precisionfluidics.com",
            "subject": f"Tax Invoice {inv_num} for {po_num}",
            "received_at": now,
            "attachments": [
                {"filename": rendered["INVOICE"][1], "mime_type": "application/pdf", "bytes": rendered["INVOICE"][0]}
            ],
        },
        {
            "message_id": f"sim-grn-{batch_code}@warehouse.internal",
            "sender": "dock-receiving@warehouse.internal",
            "subject": f"Warehouse Goods Receipt {grn_num} ({po_num})",
            "received_at": now,
            "attachments": [
                {"filename": rendered["GRN"][1], "mime_type": "application/pdf", "bytes": rendered["GRN"][0]}
            ],
        },
        {
            "message_id": f"sim-po-{batch_code}@procurement.internal",
            "sender": "buyer@procurement.internal",
            "subject": f"Approved Purchase Order {po_num}",
            "received_at": now,
            "attachments": [
                {"filename": rendered["PO"][1], "mime_type": "application/pdf", "bytes": rendered["PO"][0]}
            ],
        },
    ]

    result = harvest_document_emails(db, email_batch, ingestion_channel="EMAIL_AUTO")
    return {"batch_code": batch_code, **result}
