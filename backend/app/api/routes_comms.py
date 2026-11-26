import base64
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    CaseLinkedDocument,
    Document,
    InboxMessage,
    PoLineLedger,
    ProcessedEmail,
    ReconciliationCase,
    Vendor,
)
from app.db.session import get_db
from app.schemas.comms import (
    CommsSettingsUpdateRequest,
    EmailWebhookRequest,
    SendCaseMessageRequest,
    SimulateInboundReplyRequest,
    SimulateVendorReplyRequest,
    TestEmailRequest,
    WarehouseMagicSubmitRequest,
)
from app.services.dispute_service import simulate_vendor_credit_note_reply
from app.services.doc_linker import normalize_ref
from app.services.email_harvester import simulate_multi_email_batch
from app.services.email_transport import (
    build_discrepancy_evidence_rows,
    dispatch_outbound_email,
    is_smtp_configured,
    process_inbound_email,
    send_case_email,
    send_test_email,
)
from app.services.imap_poller import is_imap_configured, poll_imap_once
from app.services.runtime_settings import save_runtime_settings
from app.services.sla_worker import run_sla_check
from app.services.state_machine import event_bus, record_audit_event
from app.services.warehouse_portal import (
    build_warehouse_magic_url,
    create_warehouse_magic_link_and_notify,
    get_active_magic_link_for_case,
    get_magic_link_context,
    send_slack_block_kit,
    submit_magic_link_receipt,
)


router = APIRouter(prefix="/api/v1/comms", tags=["comms"])
warehouse_router = APIRouter(prefix="/api/v1/warehouse", tags=["warehouse"])


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _serialize_message(db: Session, m: InboxMessage, case: ReconciliationCase | None = None) -> dict[str, Any]:
    c = case or db.get(ReconciliationCase, m.case_id)
    att_doc = db.get(Document, m.attachment_document_id) if m.attachment_document_id else None
    evidence_rows = build_discrepancy_evidence_rows(c) if (c and m.direction == "OUTBOUND" and m.recipient_type == "VENDOR") else []
    return {
        "id": m.id,
        "case_id": m.case_id,
        "case_number": c.case_number if c else None,
        "case_status": c.status if c else None,
        "channel": m.channel,
        "direction": m.direction,
        "recipient_type": m.recipient_type,
        "recipient_address": m.recipient_address,
        "subject": m.subject,
        "body": m.body,
        "citations": m.citations_json,
        "evidence_rows": evidence_rows,
        "attachment_document_id": m.attachment_document_id,
        "attachment_doc_type": att_doc.doc_type if att_doc else None,
        "attachment_doc_number": att_doc.doc_number if att_doc else None,
        "attachment_file_url": f"/api/v1/documents/{att_doc.id}/file" if att_doc else None,
        "status": m.status,
        "approval_status": m.approval_status,
        "delivery_mode": m.delivery_mode,
        "message_id_header": m.message_id_header,
        "in_reply_to_header": m.in_reply_to_header,
        "detected_intent": m.detected_intent,
        "intent_confidence": str(m.intent_confidence) if m.intent_confidence is not None else None,
        "intent_summary": m.intent_summary,
        "sla_due_at": m.sla_due_at.isoformat() if m.sla_due_at else None,
        "escalation_count": m.escalation_count,
        "created_at": m.created_at.isoformat(),
    }


def _compute_thread_sla(messages: list[InboxMessage], case: ReconciliationCase) -> tuple[str, str, datetime | None, bool]:
    now = _utcnow()
    has_draft = any(m.direction == "OUTBOUND" and m.approval_status == "PENDING_APPROVAL" for m in messages)
    if has_draft:
        return "DRAFT_APPROVAL_NEEDED", "Draft Approval Needed", None, False

    if case.status in ("AUTO_APPROVED", "RESOLVED", "REJECTED"):
        return "RESOLVED", "Resolved", None, False

    awaiting_msgs = [
        m
        for m in messages
        if m.direction == "OUTBOUND"
        and m.status == "SENT"
        and m.approval_status in ("AUTO_SENT", "APPROVED_SENT")
    ]
    if awaiting_msgs:
        latest_out = awaiting_msgs[-1]
        if latest_out.sla_due_at:
            due = _ensure_utc(latest_out.sla_due_at)
            diff_hours = (due - now).total_seconds() / 3600.0
            if diff_hours <= 0:
                overdue_h = max(1, int(abs(diff_hours)))
                return "OVERDUE", f"SLA Overdue ({overdue_h}h)", due, True
            hrs = max(1, int(diff_hours))
            return "AWAITING", f"Awaiting · {hrs}h left", due, False
        return "AWAITING", "Awaiting Reply", None, False

    if any(m.direction == "INBOUND" for m in messages):
        return "REPLIED", "Vendor Replied", None, False

    return "AWAITING", "Active", None, False


@router.get("/messages")
def list_inbox_messages(
    case_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(InboxMessage).order_by(InboxMessage.id.desc())
    if case_id is not None:
        stmt = stmt.where(InboxMessage.case_id == case_id)
    msgs = db.scalars(stmt).all()
    return {"messages": [_serialize_message(db, m) for m in msgs]}


@router.get("/threads")
def list_comms_threads(db: Session = Depends(get_db)) -> dict[str, Any]:
    msgs = db.scalars(select(InboxMessage).order_by(InboxMessage.id.asc())).all()
    grouped: dict[int, list[InboxMessage]] = {}
    for m in msgs:
        grouped.setdefault(m.case_id, []).append(m)

    threads: list[dict[str, Any]] = []
    today = date.today()

    for case_id, case_msgs in grouped.items():
        case = db.get(ReconciliationCase, case_id)
        if not case:
            continue
        inv = db.get(Document, case.invoice_document_id)
        po = db.get(Document, case.po_document_id) if case.po_document_id else None
        vendor = db.get(Vendor, case.vendor_id) if case.vendor_id else None
        vendor_name = vendor.name if vendor else (inv.vendor_name_raw if inv else "Unknown Vendor")
        vendor_email = f"billing@{normalize_ref(vendor_name).lower()[:12]}.com"

        links = db.scalars(select(CaseLinkedDocument).where(CaseLinkedDocument.case_id == case.id)).all()
        grn_nums: list[str] = []
        cn_nums: list[str] = []
        for lk in links:
            d = db.get(Document, lk.document_id)
            if not d:
                continue
            if lk.role == "GRN":
                grn_nums.append(d.doc_number)
            elif lk.role == "CREDIT_NOTE":
                cn_nums.append(d.doc_number)

        ledgers = db.scalars(
            select(PoLineLedger).where(PoLineLedger.po_document_id == po.id)
        ).all() if po else []
        ord_qty = sum((lg.ordered_qty for lg in ledgers), Decimal("0"))
        acc_qty = sum((lg.cumulative_accepted_qty for lg in ledgers), Decimal("0"))
        rej_qty = sum((lg.cumulative_rejected_qty for lg in ledgers), Decimal("0"))
        bill_qty = sum((lg.cumulative_billed_qty for lg in ledgers), Decimal("0"))
        cred_qty = sum((lg.cumulative_credited_qty for lg in ledgers), Decimal("0"))

        sla_status, sla_label, sla_due, is_overdue = _compute_thread_sla(case_msgs, case)
        latest = case_msgs[-1]
        has_draft = any(m.direction == "OUTBOUND" and m.approval_status == "PENDING_APPROVAL" for m in case_msgs)
        is_warehouse = any(m.recipient_type == "WAREHOUSE" for m in case_msgs)
        is_resolved = case.status in ("AUTO_APPROVED", "RESOLVED", "REJECTED")
        awaiting_reply = sla_status in ("AWAITING", "OVERDUE")

        active_magic = get_active_magic_link_for_case(db, case.id)
        magic_url = build_warehouse_magic_url(active_magic.token) if active_magic else None
        disc_days_rem = (case.discount_deadline - today).days if case.discount_deadline else None

        serialized_msgs = [_serialize_message(db, m, case=case) for m in case_msgs]
        threads.append(
            {
                "case_id": case.id,
                "case_number": case.case_number,
                "vendor_name": vendor_name,
                "vendor_email": vendor_email,
                "vendor_tier": vendor.tier if vendor else "STANDARD",
                "case_status": case.status,
                "primary_channel": latest.channel,
                "recipient_type": latest.recipient_type,
                "variance_amount": str(case.variance_amount),
                "overbill_prevented_amount": str(case.overbill_prevented_amount),
                "has_pending_draft": has_draft,
                "awaiting_reply": awaiting_reply,
                "is_warehouse": is_warehouse,
                "is_resolved": is_resolved,
                "is_sla_overdue": is_overdue,
                "sla_status": sla_status,
                "sla_label": sla_label,
                "sla_due_at": sla_due.isoformat() if sla_due else None,
                "escalation_count": max((m.escalation_count for m in case_msgs), default=0),
                "latest_message": serialized_msgs[-1],
                "messages": serialized_msgs,
                "case_summary": {
                    "po_number": po.doc_number if po else (inv.po_number_ref if inv else None),
                    "grn_numbers": grn_nums,
                    "invoice_number": inv.doc_number if inv else None,
                    "credit_note_numbers": cn_nums,
                    "original_billed_total": str(case.original_billed_total),
                    "credit_adjusted_total": str(case.credit_adjusted_total),
                    "net_payable_amount": str(case.net_payable_amount),
                    "variance_amount": str(case.variance_amount),
                    "overbill_prevented_amount": str(case.overbill_prevented_amount),
                    "discount_eligible_amount": str(case.discount_eligible_amount),
                    "discount_deadline": case.discount_deadline.isoformat() if case.discount_deadline else None,
                    "discount_days_remaining": disc_days_rem,
                    "annualized_yield_pct": str(case.annualized_yield_pct) if case.annualized_yield_pct is not None else None,
                    "root_cause_summary": case.root_cause_summary,
                    "po_ledger": {
                        "ordered_qty": str(ord_qty),
                        "accepted_qty": str(acc_qty),
                        "rejected_qty": str(rej_qty),
                        "billed_qty": str(bill_qty),
                        "credited_qty": str(cred_qty),
                    },
                    "magic_link_url": magic_url,
                    "discrepancies": case.discrepancies_json or [],
                },
            }
        )

    threads.sort(
        key=lambda t: (
            0 if t["has_pending_draft"] else (1 if t["is_sla_overdue"] else 2),
            -t["latest_message"]["id"],
        )
    )
    return {"threads": threads}


@router.post("/cases/{case_id}/send")
async def send_or_approve_case_message(
    case_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    case = db.get(ReconciliationCase, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    inv = db.get(Document, case.invoice_document_id)
    po = db.get(Document, case.po_document_id) if case.po_document_id else None
    vendor = db.get(Vendor, case.vendor_id) if case.vendor_id else None
    vendor_name = vendor.name if vendor else (inv.vendor_name_raw if inv else "Vendor")
    default_email = f"billing@{normalize_ref(vendor_name).lower()[:12]}.com"

    ctype = (request.headers.get("content-type") or "").lower()
    att_bytes: bytes | None = None
    att_filename: str | None = None
    att_mime: str | None = None

    if "multipart/form-data" in ctype:
        form = await request.form()
        raw_mid = form.get("message_id")
        req = SendCaseMessageRequest(
            message_id=int(str(raw_mid)) if raw_mid not in (None, "", "null") else None,
            subject=str(form.get("subject")) if form.get("subject") is not None else None,
            body=str(form.get("body")) if form.get("body") is not None else None,
            recipient_address=str(form.get("recipient_address")) if form.get("recipient_address") is not None else None,
            recipient_type=str(form.get("recipient_type") or "VENDOR"),  # type: ignore[arg-type]
            channel=str(form.get("channel") or "EMAIL"),  # type: ignore[arg-type]
        )
        up = form.get("file")
        if isinstance(up, UploadFile) or (hasattr(up, "read") and hasattr(up, "filename")):
            att_bytes = await up.read()
            att_filename = getattr(up, "filename", None) or "attachment.pdf"
            att_mime = getattr(up, "content_type", None) or "application/pdf"
            if not att_bytes:
                att_bytes = None
    else:
        raw_body = await request.json()
        req = SendCaseMessageRequest.model_validate(raw_body)

    if req.message_id is not None:
        msg = db.get(InboxMessage, req.message_id)
        if not msg or msg.case_id != case.id:
            raise HTTPException(status_code=404, detail="Draft message not found for this case")
        if req.subject is not None and req.subject.strip():
            msg.subject = req.subject.strip()
        if req.body is not None and req.body.strip():
            msg.body = req.body.strip()
        if req.recipient_address and req.recipient_address.strip():
            msg.recipient_address = req.recipient_address.strip()

        msg.approval_status = "APPROVED_SENT"
        msg.status = "SENT"
        msg.sla_due_at = _utcnow() + timedelta(hours=24)

        delivery_error: str | None = None
        if msg.channel == "SLACK":
            if (settings.slack_webhook_url or "").strip():
                try:
                    send_slack_block_kit(settings.slack_webhook_url, {"text": f"[{case.case_number}] {msg.body}"})
                    msg.delivery_mode = "LIVE_SLACK"
                except Exception as exc:
                    delivery_error = f"Slack webhook failed: {exc}"
                    msg.delivery_mode = "SIMULATED"
            else:
                msg.delivery_mode = "SIMULATED"
        else:
            msg, delivery_error = dispatch_outbound_email(
                db,
                msg=msg,
                case=case,
                vendor_name=vendor_name,
                attachment_bytes=att_bytes,
                attachment_filename=att_filename,
                attachment_mime=att_mime,
            )

        if not delivery_error:
            record_audit_event(
                db,
                step_name="OUTBOUND_DRAFT_APPROVED_SENT",
                message=f"AP Controller approved & dispatched outbound message ({msg.delivery_mode}) to {msg.recipient_address}.",
                case_id=case.id,
                case_number=case.case_number,
                actor="HUMAN",
                payload={"message_id": msg.id, "delivery_mode": msg.delivery_mode},
            )
        db.commit()
        event_bus.publish(
            "inbox_message",
            {
                "id": msg.id,
                "case_id": case.id,
                "direction": msg.direction,
                "approval_status": msg.approval_status,
                "delivery_mode": msg.delivery_mode,
                "subject": msg.subject,
            },
        )
        return {"message": _serialize_message(db, msg, case=case), "delivery_error": delivery_error}

    if not req.body or not req.body.strip():
        raise HTTPException(status_code=400, detail="Message body is required.")

    if req.channel == "SLACK":
        _, msg_obj = create_warehouse_magic_link_and_notify(
            db,
            case=case,
            po_doc=po,
            inv_doc=inv,
            custom_message=req.body.strip(),
        )
        assert msg_obj is not None
        db.commit()
        return {"message": _serialize_message(db, msg_obj, case=case), "delivery_error": None}

    msg = send_case_email(
        db,
        case=case,
        recipient_type=req.recipient_type,
        recipient_address=req.recipient_address or (
            "receiving-dock@company.internal" if req.recipient_type == "WAREHOUSE" else default_email
        ),
        subject=req.subject or f"AP Resolution Update: {inv.doc_number if inv else case.case_number}",
        body=req.body.strip(),
        citations=case.discrepancies_json or [],
        auto_tiered=False,
        actor="HUMAN",
        attachment_bytes=att_bytes,
        attachment_filename=att_filename,
        attachment_mime=att_mime,
    )
    delivery_err = msg.intent_summary if msg.status == "FAILED" else None
    db.commit()
    return {"message": _serialize_message(db, msg, case=case), "delivery_error": delivery_err}


@router.post("/cases/{case_id}/simulate-vendor-reply")
def simulate_vendor_reply(
    case_id: int,
    req: SimulateVendorReplyRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    case = db.get(ReconciliationCase, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    try:
        return simulate_vendor_credit_note_reply(
            db,
            case,
            note=req.note if req else None,
            credit_note_number=req.credit_note_number if req else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/cases/{case_id}/simulate-inbound-reply")
def simulate_inbound_text_reply(
    case_id: int,
    req: SimulateInboundReplyRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    case = db.get(ReconciliationCase, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    vendor = db.get(Vendor, case.vendor_id) if case.vendor_id else None
    inv = db.get(Document, case.invoice_document_id)
    vname = vendor.name if vendor else (inv.vendor_name_raw if inv else "Vendor")
    default_from = (
        "receiving-dock@company.internal"
        if req.sender_type == "WAREHOUSE"
        else f"billing@{normalize_ref(vname).lower()[:12]}.com"
    )
    subject = req.subject or f"Re: [CASE-{case.case_number}] Inquiry"

    try:
        return process_inbound_email(
            db,
            from_email=req.from_email or default_from,
            subject=subject,
            body=req.body,
            sender_type=req.sender_type,
            case_id_hint=case.id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/webhooks/inbound-email")
def comms_inbound_email_webhook(
    payload: EmailWebhookRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    attachments = []
    for att in payload.attachments:
        raw = base64.b64decode(att.content_base64)
        attachments.append(
            {
                "filename": att.filename,
                "mime_type": att.mime_type,
                "bytes": raw,
            }
        )
    try:
        return process_inbound_email(
            db,
            from_email=payload.from_email,
            subject=payload.subject,
            body=payload.body,
            in_reply_to=payload.in_reply_to,
            references=payload.references,
            message_id_header=payload.message_id_header,
            attachments=attachments,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/run-sla-check")
def trigger_sla_check(db: Session = Depends(get_db)) -> dict[str, Any]:
    return run_sla_check(db)


@router.post("/test-email")
def trigger_test_email(req: TestEmailRequest | None = None) -> dict[str, Any]:
    return send_test_email(req.to_email if req else None)


@router.post("/sync-inbox")
def sync_imap_inbox(db: Session = Depends(get_db)) -> dict[str, Any]:
    if not is_imap_configured():
        return {
            "ok": False,
            "imap_configured": False,
            "error": "IMAP credentials not configured. Enter IMAP Email & 16-char App Password in Sandbox & Channel Settings.",
            "case_replies": 0,
            "harvested_emails": 0,
            "harvested_documents": 0,
            "ignored": 0,
        }
    try:
        return poll_imap_once(db)
    except Exception as exc:
        return {
            "ok": False,
            "imap_configured": True,
            "error": f"IMAP sync failed: {exc}",
            "case_replies": 0,
            "harvested_emails": 0,
            "harvested_documents": 0,
            "ignored": 0,
        }


@router.get("/harvested-emails")
def list_harvested_emails(
    limit: int = Query(default=40, le=100),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = db.scalars(select(ProcessedEmail).order_by(ProcessedEmail.id.desc()).limit(limit)).all()
    return {
        "harvested_emails": [
            {
                "id": r.id,
                "message_id": r.message_id,
                "imap_uid": r.imap_uid,
                "sender": r.sender,
                "subject": r.subject,
                "received_at": r.received_at.isoformat(),
                "route_type": r.route_type,
                "attachment_count": r.attachment_count,
                "linked_case_numbers": r.linked_case_numbers_json or [],
                "harvested_docs": r.harvested_docs_json or [],
                "processing_status": r.processing_status,
                "error_message": r.error_message,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.post("/simulate-multi-email-batch")
def simulate_multi_email_ingestion(db: Session = Depends(get_db)) -> dict[str, Any]:
    return simulate_multi_email_batch(db)


def _settings_payload() -> dict[str, Any]:
    return {
        "sandbox_recipient_email": settings.sandbox_recipient_email,
        "smtp_host": settings.smtp_host,
        "smtp_port": settings.smtp_port,
        "smtp_user": settings.smtp_user,
        "smtp_from": settings.smtp_from or settings.smtp_user or "",
        "smtp_pass_set": bool((settings.smtp_pass or "").strip()),
        "imap_host": settings.imap_host,
        "imap_port": settings.imap_port,
        "imap_user": settings.imap_user,
        "imap_pass_set": bool((settings.imap_pass or "").strip()),
        "imap_poll_interval_sec": settings.imap_poll_interval_sec,
        "slack_webhook_url": settings.slack_webhook_url,
        "auto_send_dispute_threshold_dec": str(settings.auto_send_dispute_threshold_dec),
        "app_public_url": settings.app_public_url,
        "smtp_configured": is_smtp_configured(),
        "imap_configured": is_imap_configured(),
        "slack_configured": bool((settings.slack_webhook_url or "").strip()),
        "sandbox_active": bool((settings.sandbox_recipient_email or "").strip()),
    }


@router.get("/settings")
def get_comms_settings() -> dict[str, Any]:
    return _settings_payload()


@router.post("/settings")
def update_comms_settings(
    req: CommsSettingsUpdateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    save_runtime_settings(db, req.model_dump(exclude_none=True))
    return _settings_payload()


@warehouse_router.get("/magic/{token}")
def get_warehouse_magic_link(token: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        return get_magic_link_context(db, token)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=410, detail=str(exc)) from exc


@warehouse_router.post("/magic/{token}")
async def submit_warehouse_magic_link(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ctype = (request.headers.get("content-type") or "").lower()
    slip_bytes: bytes | None = None
    slip_filename: str | None = None
    slip_mime: str | None = None

    if "multipart/form-data" in ctype:
        form = await request.form()
        inspector_name = str(form.get("inspector_name") or "Receiving Inspector").strip()
        notes = str(form.get("notes") or "").strip() or None
        raw_lines = form.get("lines_json") or form.get("lines") or "[]"
        lines_payload = json.loads(str(raw_lines))
        up = form.get("delivery_slip") or form.get("file")
        if hasattr(up, "read") and hasattr(up, "filename"):
            slip_bytes = await up.read()
            slip_filename = getattr(up, "filename", None) or "delivery_slip.jpg"
            slip_mime = getattr(up, "content_type", None) or "image/jpeg"
            if not slip_bytes:
                slip_bytes = None
    else:
        body = WarehouseMagicSubmitRequest.model_validate(await request.json())
        inspector_name = body.inspector_name
        notes = body.notes
        lines_payload = [ln.model_dump(mode="json") for ln in body.lines]

    try:
        return submit_magic_link_receipt(
            db,
            token=token,
            inspector_name=inspector_name,
            lines_payload=lines_payload,
            notes=notes,
            delivery_slip_bytes=slip_bytes,
            delivery_slip_filename=slip_filename,
            delivery_slip_mime=slip_mime,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
