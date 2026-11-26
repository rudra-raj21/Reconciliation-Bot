import secrets
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    Document,
    InboxMessage,
    ReconciliationCase,
    Vendor,
    WarehouseMagicLink,
)
from app.services.idp_extractor import register_mock_fixture
from app.services.state_machine import event_bus, record_audit_event
from synthetic_gen.generator import _build_extracted_payload
from synthetic_gen.pdf_templates import render_commercial_pdf


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def send_slack_block_kit(webhook_url: str, payload: dict[str, Any]) -> bool:
    """Post a Slack Block Kit card to an Incoming Webhook URL."""
    url = (webhook_url or "").strip()
    if not url:
        return False
    resp = httpx.post(url, json=payload, timeout=10.0)
    resp.raise_for_status()
    return True


def build_warehouse_magic_url(token: str) -> str:
    base = (settings.app_public_url or "http://localhost:3000").rstrip("/")
    return f"{base}/warehouse/confirm/{token}"


def get_active_magic_link_for_case(db: Session, case_id: int) -> WarehouseMagicLink | None:
    links = db.scalars(
        select(WarehouseMagicLink)
        .where(WarehouseMagicLink.case_id == case_id)
        .order_by(WarehouseMagicLink.id.desc())
    ).all()
    now = _utcnow()
    for lk in links:
        if lk.used_at is None and _ensure_utc(lk.expires_at) > now:
            return lk
    return None


def create_warehouse_magic_link_and_notify(
    db: Session,
    *,
    case: ReconciliationCase,
    po_doc: Document | None,
    inv_doc: Document | None,
    custom_message: str | None = None,
) -> tuple[WarehouseMagicLink, InboxMessage | None]:
    """Create (or reuse) a zero-login Warehouse Magic Link and notify via Slack/Inbox."""
    link = get_active_magic_link_for_case(db, case.id)
    if not link:
        link = WarehouseMagicLink(
            token=secrets.token_urlsafe(24),
            case_id=case.id,
            po_document_id=po_doc.id if po_doc else None,
            expires_at=_utcnow() + timedelta(days=7),
        )
        db.add(link)
        db.flush()

    magic_url = build_warehouse_magic_url(link.token)
    po_num = po_doc.doc_number if po_doc else (inv_doc.po_number_ref if inv_doc else "Unlinked PO")
    inv_num = inv_doc.doc_number if inv_doc else case.case_number
    vendor = db.get(Vendor, case.vendor_id) if case.vendor_id else None
    vendor_name = vendor.name if vendor else (inv_doc.vendor_name_raw if inv_doc else "Vendor")

    line_source = po_doc.lines if po_doc else (inv_doc.lines if inv_doc else [])
    product_lines = [ln for ln in line_source if not ln.is_surcharge]
    line_bullets = [
        f"• {ln.sku or 'SKU'}: {ln.description} — {ln.normalized_qty:,.0f} {ln.normalized_uom}"
        for ln in product_lines[:6]
    ]
    lines_preview = "\n".join(line_bullets) if line_bullets else "• See PO items in portal"

    slack_url = (settings.slack_webhook_url or "").strip()
    delivery_mode = "SIMULATED"
    channel = "SLACK" if slack_url else "SLACK"

    block_payload = {
        "text": f"Warehouse GRN Confirmation Required: {po_num} ({vendor_name})",
        "blocks": [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"Warehouse Receipt Needed — {po_num}",
                },
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"*Case:* `{case.case_number}` | *Vendor:* {vendor_name}\n"
                        f"*Invoice:* `{inv_num}` (${case.original_billed_total:,.2f})\n"
                        f"*Expected Items:*\n{lines_preview}"
                    ),
                },
            },
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Confirm Dock Receipt (Mobile Portal)"},
                        "url": magic_url,
                        "style": "primary",
                    }
                ],
            },
        ],
    }

    if slack_url:
        try:
            send_slack_block_kit(slack_url, block_payload)
            delivery_mode = "LIVE_SLACK"
        except Exception as exc:
            record_audit_event(
                db,
                step_name="SLACK_WEBHOOK_ERROR",
                message=f"Slack webhook delivery failed ({exc}); recorded in local Warehouse inbox.",
                case_id=case.id,
                case_number=case.case_number,
                actor="BOT",
            )
            delivery_mode = "SIMULATED"

    existing_wh = db.scalar(
        select(InboxMessage).where(
            InboxMessage.case_id == case.id,
            InboxMessage.recipient_type == "WAREHOUSE",
            InboxMessage.direction == "OUTBOUND",
        )
    )

    body_text = custom_message or (
        f"Hello Warehouse Receiving Team,\n\n"
        f"Vendor invoice {inv_num} (${case.original_billed_total:,.2f}) referencing {po_num} ({vendor_name}) "
        f"is awaiting Goods Receipt confirmation:\n{lines_preview}\n\n"
        f"Confirm quantities & upload delivery slip photo in 1 tap (no login needed):\n{magic_url}"
    )
    citations = [
        {
            "po_number": po_num,
            "invoice_number": inv_num,
            "magic_url": magic_url,
            "magic_token": link.token,
            "sku": ln.sku,
            "description": ln.description,
            "ordered_qty": str(ln.normalized_qty),
        }
        for ln in product_lines[:6]
    ] or [{"po_number": po_num, "invoice_number": inv_num, "magic_url": magic_url, "magic_token": link.token}]

    if existing_wh:
        if delivery_mode == "LIVE_SLACK":
            existing_wh.delivery_mode = "LIVE_SLACK"
            existing_wh.channel = "SLACK"
        if magic_url not in existing_wh.body:
            existing_wh.body = body_text
            existing_wh.citations_json = citations
        db.flush()
        return link, existing_wh

    msg = InboxMessage(
        case_id=case.id,
        channel=channel,
        direction="OUTBOUND",
        recipient_type="WAREHOUSE",
        recipient_address="warehouse-receiving@slack.internal" if slack_url else "receiving-dock@company.internal",
        subject=f"[CASE-{case.case_number}] Action Required: Confirm Delivery for {po_num}",
        body=body_text,
        citations_json=citations,
        status="SENT",
        approval_status="AUTO_SENT",
        delivery_mode=delivery_mode,
        sla_due_at=_utcnow() + timedelta(hours=24),
    )
    db.add(msg)
    db.flush()

    record_audit_event(
        db,
        step_name="WAREHOUSE_MAGIC_LINK_ISSUED",
        message=f"Generated Warehouse Magic-Link portal for {po_num} (delivery={delivery_mode}).",
        case_id=case.id,
        case_number=case.case_number,
        actor="BOT",
        payload={"magic_url": magic_url, "delivery_mode": delivery_mode},
    )
    event_bus.publish(
        "inbox_message",
        {
            "id": msg.id,
            "case_id": case.id,
            "direction": msg.direction,
            "channel": msg.channel,
            "subject": msg.subject,
        },
    )
    return link, msg


def get_magic_link_context(db: Session, token: str) -> dict[str, Any]:
    link = db.scalar(select(WarehouseMagicLink).where(WarehouseMagicLink.token == token))
    if not link:
        raise KeyError("Warehouse confirmation link not found.")
    if _ensure_utc(link.expires_at) < _utcnow():
        raise ValueError("Warehouse confirmation link has expired.")

    case = db.get(ReconciliationCase, link.case_id)
    if not case:
        raise KeyError("Linked reconciliation case not found.")
    po_doc = db.get(Document, link.po_document_id or case.po_document_id) if (link.po_document_id or case.po_document_id) else None
    inv_doc = db.get(Document, case.invoice_document_id)
    vendor = db.get(Vendor, case.vendor_id) if case.vendor_id else None

    line_source = po_doc.lines if po_doc else (inv_doc.lines if inv_doc else [])
    lines = [
        {
            "line_id": ln.id,
            "sku": ln.sku,
            "description": ln.description,
            "ordered_qty": str(ln.normalized_qty),
            "uom": ln.normalized_uom,
            "unit_price": str(ln.normalized_unit_price),
        }
        for ln in line_source
        if not ln.is_surcharge
    ]

    return {
        "token": link.token,
        "case_id": case.id,
        "case_number": case.case_number,
        "case_status": case.status,
        "po_number": po_doc.doc_number if po_doc else (inv_doc.po_number_ref if inv_doc else "Unlinked PO"),
        "invoice_number": inv_doc.doc_number if inv_doc else case.case_number,
        "vendor_name": vendor.name if vendor else (inv_doc.vendor_name_raw if inv_doc else "Vendor"),
        "already_used": link.used_at is not None,
        "expires_at": link.expires_at.isoformat(),
        "submitted_payload": link.submitted_payload_json,
        "lines": lines,
    }


def submit_magic_link_receipt(
    db: Session,
    *,
    token: str,
    inspector_name: str,
    lines_payload: list[dict[str, Any]],
    notes: str | None = None,
    delivery_slip_bytes: bytes | None = None,
    delivery_slip_filename: str | None = None,
    delivery_slip_mime: str | None = None,
) -> dict[str, Any]:
    """Convert mobile warehouse receipt submission into a real GRN document & re-reconcile."""
    from app.services.erp_ledger import broadcast_roi_update
    from app.services.ingestion import compute_sha256, ingest_bytes_and_reconcile

    link = db.scalar(select(WarehouseMagicLink).where(WarehouseMagicLink.token == token))
    if not link:
        raise KeyError("Warehouse confirmation link not found.")
    if _ensure_utc(link.expires_at) < _utcnow():
        raise ValueError("Warehouse confirmation link has expired.")
    if link.used_at is not None:
        raise ValueError("Warehouse receipt has already been submitted for this confirmation link.")

    case = db.get(ReconciliationCase, link.case_id)
    if not case:
        raise KeyError("Linked reconciliation case not found.")
    po_doc = db.get(Document, link.po_document_id or case.po_document_id) if (link.po_document_id or case.po_document_id) else None
    inv_doc = db.get(Document, case.invoice_document_id)
    vendor = db.get(Vendor, case.vendor_id) if case.vendor_id else None
    po_num = po_doc.doc_number if po_doc else (inv_doc.po_number_ref if inv_doc else f"PO-{case.id}")
    vendor_name = vendor.name if vendor else (po_doc.vendor_name_raw if po_doc else (inv_doc.vendor_name_raw if inv_doc else "Vendor"))

    source_lines = [ln for ln in (po_doc.lines if po_doc else (inv_doc.lines if inv_doc else [])) if not ln.is_surcharge]
    by_line_id = {ln.id: ln for ln in source_lines}
    by_sku = {(ln.sku or "").upper(): ln for ln in source_lines if ln.sku}

    grn_lines: list[dict[str, Any]] = []
    grn_subtotal = Decimal("0.00")
    for idx, entry in enumerate(lines_payload, start=1):
        src_line = None
        if entry.get("line_id") and int(entry["line_id"]) in by_line_id:
            src_line = by_line_id[int(entry["line_id"])]
        elif entry.get("sku") and str(entry["sku"]).upper() in by_sku:
            src_line = by_sku[str(entry["sku"]).upper()]
        elif idx - 1 < len(source_lines):
            src_line = source_lines[idx - 1]

        raw_acc = entry.get("accepted_qty")
        raw_rec = entry.get("received_qty")
        raw_rej = entry.get("rejected_qty")
        acc = (
            Decimal(str(raw_acc if raw_acc is not None else (raw_rec if raw_rec is not None else "0")))
        ).quantize(Decimal("0.01"))
        rej = (Decimal(str(raw_rej if raw_rej is not None else "0"))).quantize(Decimal("0.01"))
        rec = (Decimal(str(raw_rec)) if raw_rec is not None else (acc + rej)).quantize(Decimal("0.01"))
        unit_price = src_line.normalized_unit_price if src_line else Decimal(str(entry.get("unit_price", "0.00")))
        lt = (acc * unit_price).quantize(Decimal("0.01"))
        grn_subtotal += lt

        grn_lines.append(
            {
                "line_id": f"GRN-L{idx}",
                "sku": (src_line.sku if src_line else entry.get("sku")) or f"SKU-{idx}",
                "description": (src_line.description if src_line else entry.get("description")) or f"Item {idx}",
                "quantity": f"{rec}",
                "accepted_quantity": f"{acc}",
                "rejected_quantity": f"{rej}",
                "rejection_reason": entry.get("rejection_reason") or None,
                "uom": src_line.normalized_uom if src_line else (entry.get("uom") or "UNIT"),
                "unit_price": f"{unit_price.quantize(Decimal('0.01'))}",
                "line_total": f"{lt:.2f}",
            }
        )

    if not grn_lines:
        raise ValueError("At least one line item receipt quantity is required.")

    grn_num = f"GRN-WH-{po_num}-{token[:6].upper()}"
    today_str = date.today().isoformat()
    spec: dict[str, Any] = {
        "doc_type": "GRN",
        "doc_number": grn_num,
        "po_number": po_num,
        "vendor_name": vendor_name,
        "vendor_tax_id": vendor.tax_id if vendor else (po_doc.vendor_tax_id_raw if po_doc else None),
        "vendor_bank_account": vendor.bank_account_number if vendor else None,
        "issue_date": today_str,
        "due_date": today_str,
        "payment_terms": po_doc.payment_terms if po_doc else "Net 30",
        "subtotal": f"{grn_subtotal:.2f}",
        "tax_amount": "0.00",
        "surcharge_total": "0.00",
        "grand_total": f"{grn_subtotal:.2f}",
        "line_items": grn_lines,
        "notes": f"Confirmed via Mobile Warehouse Portal by {inspector_name or 'Receiving Inspector'}. {notes or ''}".strip(),
    }

    # Always render a commercial GRN PDF for crisp DocumentCanvas preview + bboxes;
    # if a dock delivery-slip photo was attached, store it alongside or use it directly if valid.
    grn_pdf_path = Path(settings.generated_dir) / "grns" / f"{grn_num}.pdf"
    bboxes = render_commercial_pdf(grn_pdf_path, spec)
    extracted_gt = _build_extracted_payload(spec, bboxes)

    if delivery_slip_bytes and delivery_slip_filename:
        slip_sha = compute_sha256(delivery_slip_bytes)
        slip_path = Path(settings.upload_dir) / f"{slip_sha[:12]}_{Path(delivery_slip_filename).name}"
        slip_path.write_bytes(delivery_slip_bytes)
        file_bytes = delivery_slip_bytes
        existing_file_path = slip_path
        filename = delivery_slip_filename
        mime_type = delivery_slip_mime or "image/jpeg"
        sha = slip_sha
    else:
        file_bytes = grn_pdf_path.read_bytes()
        existing_file_path = grn_pdf_path
        filename = grn_pdf_path.name
        mime_type = "application/pdf"
        sha = compute_sha256(file_bytes)

    register_mock_fixture(sha, extracted_gt)

    link.used_at = _utcnow()
    link.submitted_payload_json = {
        "inspector_name": inspector_name,
        "notes": notes,
        "grn_number": grn_num,
        "lines": grn_lines,
        "has_delivery_slip": bool(delivery_slip_bytes),
    }

    outbound_wh = db.scalar(
        select(InboxMessage).where(
            InboxMessage.case_id == case.id,
            InboxMessage.recipient_type == "WAREHOUSE",
            InboxMessage.direction == "OUTBOUND",
        )
    )
    if outbound_wh:
        outbound_wh.status = "REPLIED"

    grn_doc, updated_cases = ingest_bytes_and_reconcile(
        db,
        file_bytes=file_bytes,
        filename=filename,
        mime_type=mime_type,
        ingestion_channel="PORTAL",
        scenario_tag=case.scenario_tag,
        existing_file_path=existing_file_path,
    )

    refreshed_case = db.get(ReconciliationCase, case.id) or (updated_cases[0] if updated_cases else case)

    qty_summary = ", ".join(
        f"{ln['sku']}: {ln['accepted_quantity']} accepted / {ln['rejected_quantity']} rejected"
        for ln in grn_lines
    )
    inbound_msg = InboxMessage(
        case_id=case.id,
        channel="SLACK" if (outbound_wh and outbound_wh.channel == "SLACK") else "EMAIL",
        direction="INBOUND",
        recipient_type="WAREHOUSE",
        recipient_address=inspector_name or "Warehouse Inspector",
        subject=f"Re: [CASE-{case.case_number}] Warehouse Receipt Confirmed ({grn_num})",
        body=(
            f"Warehouse receipt confirmed via Mobile Magic-Link Portal by {inspector_name or 'Receiving Dock'}.\n\n"
            f"Generated GRN: {grn_num} for {po_num}\n"
            f"Line Quantities: {qty_summary}\n"
            f"Case Re-Reconciliation Result: {refreshed_case.status} (Net Payable: ${refreshed_case.net_payable_amount:,.2f})"
        ),
        citations_json=[{"grn_number": grn_num, "po_number": po_num, "inspector": inspector_name}],
        attachment_document_id=grn_doc.id,
        status="REPLIED",
        approval_status="AUTO_SENT",
        delivery_mode="SIMULATED",
        detected_intent="PARTIAL_SHIPMENT_CONFIRMED",
        intent_confidence=Decimal("1.000"),
        intent_summary=f"Warehouse submitted GRN {grn_num} via Mobile Portal ({qty_summary}).",
    )
    db.add(inbound_msg)
    db.flush()

    record_audit_event(
        db,
        step_name="WAREHOUSE_PORTAL_GRN_SUBMITTED",
        message=f"Warehouse inspector '{inspector_name}' submitted GRN {grn_num} via mobile magic link -> Case status {refreshed_case.status}.",
        case_id=refreshed_case.id,
        case_number=refreshed_case.case_number,
        document_id=grn_doc.id,
        actor="HUMAN",
        document_sha256=sha,
    )

    db.commit()
    broadcast_roi_update(db)
    event_bus.publish(
        "inbox_message",
        {
            "id": inbound_msg.id,
            "case_id": refreshed_case.id,
            "direction": "INBOUND",
            "subject": inbound_msg.subject,
            "attachment_document_id": grn_doc.id,
        },
    )

    return {
        "case_id": refreshed_case.id,
        "case_number": refreshed_case.case_number,
        "status": refreshed_case.status,
        "grn_document_id": grn_doc.id,
        "grn_number": grn_num,
        "net_payable_amount": str(refreshed_case.net_payable_amount),
        "message_id": inbound_msg.id,
    }
