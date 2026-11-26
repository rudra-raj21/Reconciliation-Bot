import html as html_lib
import re
import smtplib
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Document, InboxMessage, ReconciliationCase, Vendor
from app.services.intent_parser import apply_intent_side_effects, classify_inbound_reply
from app.services.state_machine import event_bus, record_audit_event


_CASE_TOKEN_RE = re.compile(r"\[?CASE-([A-Za-z0-9\-_]+)\]?", re.I)
_SANDBOX_PREFIX_RE = re.compile(r"^(\[SANDBOX\s*->[^\]]+\]\s*)+", re.I)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def generate_message_id(case_number: str) -> str:
    safe_case = re.sub(r"[^A-Za-z0-9.\-_]", "-", case_number)
    return f"<case-{safe_case}-{uuid.uuid4().hex[:10]}@reconcilebot.local>"


def ensure_case_subject_tag(subject: str, case_number: str) -> str:
    tag = f"[CASE-{case_number}]"
    if tag.lower() in (subject or "").lower():
        return subject.strip()
    return f"{tag} {subject}".strip()


def format_sandbox_subject(subject: str, vendor_name: str, case_number: str) -> str:
    """Format `[SANDBOX -> {vendor_name}] [CASE-{case_number}] {subject}` without duplicating prefixes."""
    stripped = _SANDBOX_PREFIX_RE.sub("", subject or "").strip()
    tagged = ensure_case_subject_tag(stripped, case_number)
    return f"[SANDBOX -> {vendor_name}] {tagged}".strip()


def is_smtp_configured() -> bool:
    return bool(
        (settings.smtp_host or "").strip()
        and (settings.smtp_user or "").strip()
        and (settings.smtp_pass or "").strip()
    )


def effective_reply_to_address() -> str:
    return (
        (settings.imap_user or "").strip()
        or (settings.smtp_user or "").strip()
        or (settings.smtp_from or "").strip()
    )


def build_discrepancy_evidence_rows(case: ReconciliationCase) -> list[dict[str, str]]:
    """Build grounded SKU / Ordered / Accepted / Billed / Variance rows for emails & UI cards."""
    rows: list[dict[str, str]] = []
    for al in case.line_alignments_json or []:
        ord_q = Decimal(str(al.get("ordered_qty", "0")))
        acc_q = Decimal(str(al.get("accepted_qty", "0")))
        bill_q = Decimal(str(al.get("billed_qty", "0")))
        unit_p = Decimal(str(al.get("inv_unit_price") or al.get("po_unit_price") or "0"))
        var_amt = max(Decimal("0"), (bill_q - acc_q) * unit_p).quantize(Decimal("0.01"))
        rows.append(
            {
                "sku": str(al.get("sku") or "LINE"),
                "description": str(al.get("inv_description") or al.get("po_description") or "Item"),
                "ordered": f"{ord_q:,.0f}",
                "accepted": f"{acc_q:,.0f}",
                "billed": f"{bill_q:,.0f}",
                "variance": f"${var_amt:,.2f}",
            }
        )

    if not rows:
        for d in case.discrepancies_json or []:
            imp = Decimal(str(d.get("financial_impact", "0"))).quantize(Decimal("0.01"))
            rows.append(
                {
                    "sku": str(d.get("code", "DISCREPANCY")),
                    "description": str(d.get("title", "Discrepancy")),
                    "ordered": "—",
                    "accepted": "—",
                    "billed": "—",
                    "variance": f"${imp:,.2f}",
                }
            )
    return rows


def render_case_email_html(
    case: ReconciliationCase,
    subject: str,
    body: str,
    rows: list[dict[str, str]],
) -> str:
    body_html = "<br/>".join(html_lib.escape(line) for line in body.splitlines())
    row_html = ""
    for r in rows:
        row_html += (
            "<tr>"
            f"<td style='padding:8px 10px;border-bottom:1px solid #e2e8f0;font-family:monospace;'>{html_lib.escape(r['sku'])}</td>"
            f"<td style='padding:8px 10px;border-bottom:1px solid #e2e8f0;'>{html_lib.escape(r['description'])}</td>"
            f"<td style='padding:8px 10px;border-bottom:1px solid #e2e8f0;text-align:right;'>{html_lib.escape(r['ordered'])}</td>"
            f"<td style='padding:8px 10px;border-bottom:1px solid #e2e8f0;text-align:right;'>{html_lib.escape(r['accepted'])}</td>"
            f"<td style='padding:8px 10px;border-bottom:1px solid #e2e8f0;text-align:right;'>{html_lib.escape(r['billed'])}</td>"
            f"<td style='padding:8px 10px;border-bottom:1px solid #e2e8f0;text-align:right;font-weight:600;color:#be123c;'>{html_lib.escape(r['variance'])}</td>"
            "</tr>"
        )

    table_section = ""
    if rows:
        table_section = (
            "<table style='width:100%;border-collapse:collapse;margin:16px 0;font-size:13px;border:1px solid #e2e8f0;'>"
            "<thead><tr style='background:#f8fafc;color:#475569;text-align:left;'>"
            "<th style='padding:8px 10px;border-bottom:1px solid #e2e8f0;'>SKU</th>"
            "<th style='padding:8px 10px;border-bottom:1px solid #e2e8f0;'>Item</th>"
            "<th style='padding:8px 10px;border-bottom:1px solid #e2e8f0;text-align:right;'>Ordered</th>"
            "<th style='padding:8px 10px;border-bottom:1px solid #e2e8f0;text-align:right;'>Accepted</th>"
            "<th style='padding:8px 10px;border-bottom:1px solid #e2e8f0;text-align:right;'>Billed</th>"
            "<th style='padding:8px 10px;border-bottom:1px solid #e2e8f0;text-align:right;'>Variance</th>"
            f"</tr></thead><tbody>{row_html}</tbody></table>"
        )

    return (
        "<!doctype html><html><body style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;color:#0f172a;background:#f8fafc;padding:24px;'>"
        "<div style='max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;padding:24px;'>"
        f"<div style='font-size:11px;font-weight:600;color:#2563eb;text-transform:uppercase;letter-spacing:0.06em;'>ReconcileBot AP Resolution Center • [CASE-{html_lib.escape(case.case_number)}]</div>"
        f"<h2 style='margin:8px 0 14px;font-size:16px;color:#0f172a;'>{html_lib.escape(subject)}</h2>"
        f"<div style='font-size:13px;line-height:1.6;color:#334155;'>{body_html}</div>"
        f"{table_section}"
        "<div style='margin-top:18px;padding-top:12px;border-top:1px solid #f1f5f9;font-size:11px;color:#64748b;'>"
        f"Reply directly to this email keeping [CASE-{html_lib.escape(case.case_number)}] in the subject to attach your Credit Note or response automatically."
        "</div></div></body></html>"
    )


def build_outbound_email_message(
    *,
    to_addr: str,
    subject: str,
    body: str,
    html_body: str,
    message_id_header: str,
    attachment_bytes: bytes | None = None,
    attachment_filename: str | None = None,
    attachment_mime: str | None = None,
) -> EmailMessage:
    email_msg = EmailMessage()
    from_addr = (settings.smtp_from or settings.smtp_user or "ap-bot@reconcilebot.local").strip()
    reply_to = effective_reply_to_address()

    email_msg["Subject"] = subject
    email_msg["From"] = from_addr
    email_msg["To"] = to_addr
    if reply_to:
        email_msg["Reply-To"] = reply_to
    email_msg["Message-ID"] = message_id_header
    email_msg.set_content(body)
    email_msg.add_alternative(html_body, subtype="html")
    if attachment_bytes and attachment_filename:
        maintype, _, subtype = (attachment_mime or "application/pdf").partition("/")
        email_msg.add_attachment(
            attachment_bytes,
            maintype=maintype or "application",
            subtype=subtype or "octet-stream",
            filename=attachment_filename,
        )
    return email_msg


def dispatch_outbound_email(
    db: Session,
    *,
    msg: InboxMessage,
    case: ReconciliationCase,
    vendor_name: str,
    attachment_bytes: bytes | None = None,
    attachment_filename: str | None = None,
    attachment_mime: str | None = None,
) -> tuple[InboxMessage, str | None]:
    """Apply Judge Sandbox override, Reply-To, Message-ID and send via SMTP if configured."""
    sandbox_email = (settings.sandbox_recipient_email or "").strip()

    if sandbox_email:
        msg.subject = format_sandbox_subject(msg.subject, vendor_name, case.case_number)
        effective_to = sandbox_email
        msg.recipient_address = sandbox_email
    else:
        msg.subject = ensure_case_subject_tag(msg.subject, case.case_number)
        effective_to = msg.recipient_address

    if not msg.message_id_header:
        msg.message_id_header = generate_message_id(case.case_number)

    evidence_rows = build_discrepancy_evidence_rows(case)
    smtp_ready = is_smtp_configured()
    delivery_error: str | None = None

    if smtp_ready:
        email_msg = build_outbound_email_message(
            to_addr=effective_to,
            subject=msg.subject,
            body=msg.body,
            html_body=render_case_email_html(case, msg.subject, msg.body, evidence_rows),
            message_id_header=msg.message_id_header,
            attachment_bytes=attachment_bytes,
            attachment_filename=attachment_filename,
            attachment_mime=attachment_mime,
        )
        try:
            with smtplib.SMTP(settings.smtp_host.strip(), int(settings.smtp_port), timeout=15) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(settings.smtp_user.strip(), settings.smtp_pass)
                server.send_message(email_msg)
            msg.delivery_mode = "SANDBOX_REDIRECT" if sandbox_email else "LIVE_SMTP"
            if msg.status == "FAILED":
                msg.status = "SENT"
        except Exception as exc:
            delivery_error = f"SMTP delivery failed: {exc}"
            msg.delivery_mode = "SANDBOX_REDIRECT" if sandbox_email else "LIVE_SMTP"
            msg.status = "FAILED"
            msg.intent_summary = delivery_error
            record_audit_event(
                db,
                step_name="OUTBOUND_EMAIL_ERROR",
                message=delivery_error,
                case_id=case.id,
                case_number=case.case_number,
                actor="BOT",
                payload={"to": effective_to, "smtp_host": settings.smtp_host},
            )
    else:
        msg.delivery_mode = "SANDBOX_REDIRECT" if sandbox_email else "SIMULATED"

    db.flush()
    return msg, delivery_error


def send_test_email(to_email: str | None = None) -> dict[str, Any]:
    """Send a real diagnostic test email via SMTP to verify Judge Sandbox & Gmail delivery."""
    target = (
        (to_email or "").strip()
        or (settings.sandbox_recipient_email or "").strip()
        or (settings.smtp_user or "").strip()
    )
    if not target:
        return {"ok": False, "error": "No target email configured. Set Judge Sandbox Recipient Email or SMTP User first."}
    if not is_smtp_configured():
        return {
            "ok": False,
            "error": "SMTP credentials incomplete. Configure SMTP Host, SMTP Email User, and SMTP App Password first.",
        }

    reply_to = effective_reply_to_address()
    msg_id = generate_message_id("TEST")
    email_msg = build_outbound_email_message(
        to_addr=target,
        subject="[ReconcileBot] SMTP & Judge Sandbox Test Email",
        body=(
            "This is a test email from ReconcileBot AP Resolution Center.\n\n"
            f"SMTP Host: {settings.smtp_host}:{settings.smtp_port}\n"
            f"Reply-To: {reply_to}\n"
            "If you reply directly to this thread with [CASE-...] in a live case, ReconcileBot will ingest your response via IMAP."
        ),
        html_body=(
            "<div style='font-family:sans-serif;padding:20px;border:1px solid #e2e8f0;border-radius:10px;'>"
            "<h3 style='margin:0 0 8px;'>ReconcileBot SMTP &amp; Sandbox Connected</h3>"
            f"<p style='font-size:13px;color:#334155;'>Sent to <strong>{html_lib.escape(target)}</strong> via <code>{html_lib.escape(settings.smtp_host)}</code>.</p>"
            f"<p style='font-size:12px;color:#64748b;'>Reply-To configured as: <code>{html_lib.escape(reply_to)}</code></p>"
            "</div>"
        ),
        message_id_header=msg_id,
    )
    try:
        with smtplib.SMTP(settings.smtp_host.strip(), int(settings.smtp_port), timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(settings.smtp_user.strip(), settings.smtp_pass)
            server.send_message(email_msg)
        return {
            "ok": True,
            "message": f"Test email sent successfully to {target} (Reply-To: {reply_to}).",
            "to": target,
            "reply_to": reply_to,
        }
    except Exception as exc:
        return {"ok": False, "error": f"SMTP send failed: {exc}"}


def send_case_email(
    db: Session,
    *,
    case: ReconciliationCase,
    recipient_type: str,
    recipient_address: str,
    subject: str,
    body: str,
    citations: list[dict[str, Any]] | None = None,
    auto_tiered: bool = False,
    force_approval: bool = False,
    actor: str = "BOT",
    attachment_document_id: int | None = None,
    attachment_bytes: bytes | None = None,
    attachment_filename: str | None = None,
    attachment_mime: str | None = None,
) -> InboxMessage:
    """Create and send (or hold in PENDING_APPROVAL if over threshold or BEC fraud hold) an outbound case email."""
    vendor = db.get(Vendor, case.vendor_id) if case.vendor_id else None
    inv = db.get(Document, case.invoice_document_id)
    vendor_name = vendor.name if vendor else (inv.vendor_name_raw if inv else "Vendor")

    variance = max(
        case.overbill_prevented_amount,
        case.fraud_prevented_amount,
        case.variance_amount,
    )
    threshold = settings.auto_send_dispute_threshold_dec
    has_bec = force_approval or any(
        d.get("code") == "BEC_BANK_MISMATCH"
        for d in (case.discrepancies_json or [])
    )

    requires_approval = (
        auto_tiered
        and recipient_type == "VENDOR"
        and (has_bec or variance > threshold)
    )

    tagged_subject = ensure_case_subject_tag(subject, case.case_number)
    msg_id_hdr = generate_message_id(case.case_number)

    msg = InboxMessage(
        case_id=case.id,
        channel="EMAIL",
        direction="OUTBOUND",
        recipient_type=recipient_type,
        recipient_address=recipient_address,
        subject=tagged_subject,
        body=body,
        citations_json=citations if citations is not None else (case.discrepancies_json or []),
        attachment_document_id=attachment_document_id,
        status="DRAFT" if requires_approval else "SENT",
        approval_status="PENDING_APPROVAL" if requires_approval else ("AUTO_SENT" if actor == "BOT" else "APPROVED_SENT"),
        delivery_mode="SIMULATED",
        message_id_header=msg_id_hdr,
        sla_due_at=None if requires_approval else (_utcnow() + timedelta(hours=24)),
    )
    db.add(msg)
    db.flush()

    if requires_approval:
        record_audit_event(
            db,
            step_name="DISPUTE_DRAFT_QUEUED",
            message=(
                f"Dispute for {case.case_number} (${variance:,.2f} > ${threshold:,.2f} threshold) "
                "queued as PENDING_APPROVAL draft before external send."
            ),
            case_id=case.id,
            case_number=case.case_number,
            actor="BOT",
            payload={"message_id": msg.id, "variance": str(variance), "threshold": str(threshold)},
        )
    else:
        _, delivery_error = dispatch_outbound_email(
            db,
            msg=msg,
            case=case,
            vendor_name=vendor_name,
            attachment_bytes=attachment_bytes,
            attachment_filename=attachment_filename,
            attachment_mime=attachment_mime,
        )
        if not delivery_error:
            record_audit_event(
                db,
                step_name="OUTBOUND_EMAIL_DISPATCHED",
                message=f"Dispatched {msg.approval_status} email to {msg.recipient_address} ({msg.delivery_mode}): {msg.subject}",
                case_id=case.id,
                case_number=case.case_number,
                actor=actor,
                payload={"message_id": msg.id, "delivery_mode": msg.delivery_mode},
            )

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
    return msg


def resolve_case_for_inbound(
    db: Session,
    *,
    subject: str,
    body: str,
    in_reply_to: str | None = None,
    references: str | None = None,
    case_id_hint: int | None = None,
    allow_doc_number_fallback: bool = True,
) -> ReconciliationCase | None:
    if case_id_hint is not None:
        return db.get(ReconciliationCase, case_id_hint)

    # 1. Exact In-Reply-To or References header matching InboxMessage.message_id_header
    ref_candidates: list[str] = []
    if in_reply_to:
        ref_candidates.append(in_reply_to.strip())
    if references:
        for tok in references.split():
            tok_clean = tok.strip()
            if tok_clean:
                ref_candidates.append(tok_clean)

    for msg_id_tok in ref_candidates:
        parent = db.scalar(
            select(InboxMessage).where(InboxMessage.message_id_header == msg_id_tok)
        )
        if parent:
            c = db.get(ReconciliationCase, parent.case_id)
            if c:
                return c

    # 2. Case-insensitive [CASE-...] token anywhere in subject or body
    for text in (subject or "", body or ""):
        for match in _CASE_TOKEN_RE.finditer(text):
            token = match.group(1).strip()
            candidates = [f"CASE-{token}", token]
            for cand in candidates:
                c = db.scalar(
                    select(ReconciliationCase).where(ReconciliationCase.case_number == cand)
                )
                if c:
                    return c

    if not allow_doc_number_fallback:
        return None

    # 3. Document number fallback (INV-..., PO-...)
    combined = f"{subject} {body}".upper()
    docs = db.scalars(select(Document).where(Document.doc_type.in_(["INVOICE", "PO"]))).all()
    for d in docs:
        if d.doc_number and d.doc_number.upper() in combined:
            if d.doc_type == "INVOICE":
                c = db.scalar(select(ReconciliationCase).where(ReconciliationCase.invoice_document_id == d.id))
            else:
                c = db.scalar(select(ReconciliationCase).where(ReconciliationCase.po_document_id == d.id))
            if c:
                return c

    return None


def process_inbound_email(
    db: Session,
    *,
    from_email: str,
    subject: str,
    body: str,
    in_reply_to: str | None = None,
    references: str | None = None,
    message_id_header: str | None = None,
    sender_type: str | None = None,
    attachments: list[dict[str, Any]] | None = None,
    case_id_hint: int | None = None,
) -> dict[str, Any]:
    """Match an inbound email/reply to a case, ingest any attached Credit Note/GRN/Invoice, and parse intent."""
    from app.services.erp_ledger import broadcast_roi_update
    from app.services.ingestion import compute_sha256, ingest_bytes_and_reconcile

    if message_id_header:
        existing_msg = db.scalar(
            select(InboxMessage).where(InboxMessage.message_id_header == message_id_header.strip())
        )
        if existing_msg:
            case_obj = db.get(ReconciliationCase, existing_msg.case_id)
            return {
                "deduplicated": True,
                "message_id": existing_msg.id,
                "case_id": existing_msg.case_id,
                "case_number": case_obj.case_number if case_obj else None,
                "case_status": case_obj.status if case_obj else None,
                "detected_intent": existing_msg.detected_intent,
            }

    case = resolve_case_for_inbound(
        db,
        subject=subject,
        body=body,
        in_reply_to=in_reply_to,
        references=references,
        case_id_hint=case_id_hint,
        allow_doc_number_fallback=True,
    )
    if not case:
        raise ValueError("Could not match inbound email to any reconciliation case via In-Reply-To, References, or [CASE-...] token.")

    ingested_docs: list[Document] = []
    for att in attachments or []:
        raw_bytes: bytes = att["bytes"]
        filename: str = att.get("filename") or "attachment.pdf"
        mime_type: str = att.get("mime_type") or "application/pdf"
        sha = compute_sha256(raw_bytes)
        save_path = Path(settings.upload_dir) / f"{sha[:12]}_{Path(filename).name}"
        save_path.write_bytes(raw_bytes)

        doc, _updated_cases = ingest_bytes_and_reconcile(
            db,
            file_bytes=raw_bytes,
            filename=filename,
            mime_type=mime_type,
            ingestion_channel="EMAIL",
            scenario_tag=case.scenario_tag,
            existing_file_path=save_path,
        )
        ingested_docs.append(doc)

    attachment_doc_types = [d.doc_type for d in ingested_docs]
    first_att_doc_id = ingested_docs[0].id if ingested_docs else None
    intent_result = classify_inbound_reply(body, subject=subject, attachment_doc_types=attachment_doc_types)

    inferred_sender_type = sender_type or (
        "WAREHOUSE"
        if any(k in (from_email or "").lower() for k in ("warehouse", "receiving", "dock"))
        else "VENDOR"
    )

    outbound_msgs = db.scalars(
        select(InboxMessage).where(
            InboxMessage.case_id == case.id,
            InboxMessage.direction == "OUTBOUND",
        )
    ).all()
    for om in outbound_msgs:
        if om.status in ("SENT", "DRAFT", "FAILED"):
            om.status = "REPLIED"

    inbound = InboxMessage(
        case_id=case.id,
        channel="EMAIL",
        direction="INBOUND",
        recipient_type=inferred_sender_type,
        recipient_address=from_email,
        subject=ensure_case_subject_tag(subject, case.case_number),
        body=body,
        citations_json=[
            {
                "intent": intent_result["detected_intent"],
                "promised_amount": intent_result.get("promised_amount"),
                "promised_date": intent_result.get("promised_date"),
                "backorder_eta": intent_result.get("backorder_eta"),
                "attached_doc_ids": [d.id for d in ingested_docs],
            }
        ],
        attachment_document_id=first_att_doc_id,
        status="REPLIED",
        approval_status="AUTO_SENT",
        delivery_mode="LIVE_SMTP" if (settings.imap_user and settings.imap_pass) else "SIMULATED",
        message_id_header=message_id_header,
        in_reply_to_header=in_reply_to,
        detected_intent=intent_result["detected_intent"],
        intent_confidence=intent_result["intent_confidence"],
        intent_summary=intent_result["intent_summary"],
    )
    db.add(inbound)
    db.flush()

    refreshed_case = db.get(ReconciliationCase, case.id) or case
    apply_intent_side_effects(db, refreshed_case, intent_result, message_id=inbound.id)

    # If a Revised INVOICE PDF was attached directly to a non-fraud quarantined/disputed thread and cleared cleanly,
    # resolve the original thread cleanly while keeping any BEC fraud hold strictly locked.
    has_bec_lock = any(
        d.get("code") in ("BEC_BANK_MISMATCH", "NEAR_DUPLICATE_INVOICE")
        for d in (refreshed_case.discrepancies_json or [])
    )
    if (
        not has_bec_lock
        and refreshed_case.status in ("DISPUTED", "QUARANTINED")
        and any(d.doc_type == "INVOICE" for d in ingested_docs)
    ):
        rev_inv = next(d for d in ingested_docs if d.doc_type == "INVOICE")
        rev_case = db.scalar(select(ReconciliationCase).where(ReconciliationCase.invoice_document_id == rev_inv.id))
        if rev_case and rev_case.id != refreshed_case.id and rev_case.status == "AUTO_APPROVED":
            from app.services.state_machine import transition_case_state

            refreshed_case.root_cause_summary = (
                f"Superseded & resolved via Revised Invoice {rev_inv.doc_number} ({rev_case.case_number})."
            )
            transition_case_state(
                db,
                refreshed_case,
                "RESOLVED",
                step_name="REVISED_INVOICE_RESOLVED",
                message=refreshed_case.root_cause_summary,
                actor="BOT",
                document_id=rev_inv.id,
            )

    db.commit()
    broadcast_roi_update(db)
    event_bus.publish(
        "inbox_message",
        {
            "id": inbound.id,
            "case_id": refreshed_case.id,
            "direction": "INBOUND",
            "detected_intent": inbound.detected_intent,
            "subject": inbound.subject,
            "attachment_document_id": first_att_doc_id,
        },
    )
    event_bus.publish(
        "case_updated",
        {
            "id": inbound.id,
            "case_id": refreshed_case.id,
            "case_number": refreshed_case.case_number,
            "step_name": "INBOUND_EMAIL_PROCESSED",
            "to_state": refreshed_case.status,
            "actor": "BOT",
            "message": f"Processed inbound {inferred_sender_type} reply ({inbound.detected_intent}).",
        },
    )

    return {
        "deduplicated": False,
        "message_id": inbound.id,
        "case_id": refreshed_case.id,
        "case_number": refreshed_case.case_number,
        "case_status": refreshed_case.status,
        "net_payable_amount": str(refreshed_case.net_payable_amount),
        "detected_intent": inbound.detected_intent,
        "intent_confidence": str(inbound.intent_confidence),
        "intent_summary": inbound.intent_summary,
        "ingested_document_ids": [d.id for d in ingested_docs],
    }
