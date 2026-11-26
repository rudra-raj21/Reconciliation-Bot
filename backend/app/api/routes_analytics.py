import html as html_lib
import smtplib
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import ErpGlEntry, Vendor
from app.db.session import get_db
from app.services.boardroom_brief import (
    build_boardroom_brief,
    render_brief_csv,
    render_brief_markdown,
    render_brief_pdf,
    serialize_brief_json,
)
from app.services.email_transport import (
    build_outbound_email_message,
    generate_message_id,
    is_smtp_configured,
)
from app.services.erp_ledger import compute_roi_metrics, get_discount_optimizer_queue
from app.services.state_machine import record_audit_event


router = APIRouter(prefix="/api/v1", tags=["analytics"])


class BoardroomBriefEmailRequest(BaseModel):
    recipient_email: str | None = None


@router.get("/analytics/roi")
def get_roi_metrics(db: Session = Depends(get_db)) -> dict[str, Any]:
    return compute_roi_metrics(db)


@router.get("/treasury/discount-optimizer")
def get_discount_optimizer(db: Session = Depends(get_db)) -> dict[str, Any]:
    return {"items": get_discount_optimizer_queue(db)}


@router.get("/analytics/vendors")
def list_vendors_with_risk(db: Session = Depends(get_db)) -> dict[str, Any]:
    vendors = db.scalars(select(Vendor).order_by(Vendor.risk_score.desc())).all()
    out = []
    for v in vendors:
        disc_pct = (
            round((v.historical_discrepancy_count / v.historical_invoice_count) * 100.0, 1)
            if v.historical_invoice_count > 0
            else 0.0
        )
        risk_tier = "HIGH" if float(v.risk_score) >= 20.0 else ("MEDIUM" if float(v.risk_score) >= 10.0 else "LOW")
        out.append(
            {
                "id": v.id,
                "vendor_code": v.vendor_code,
                "name": v.name,
                "tax_id": v.tax_id,
                "tier": v.tier,
                "bank_account_number": v.bank_account_number,
                "bank_routing_code": v.bank_routing_code,
                "historical_invoice_count": v.historical_invoice_count,
                "historical_discrepancy_count": v.historical_discrepancy_count,
                "discrepancy_rate_pct": disc_pct,
                "risk_score": str(v.risk_score),
                "risk_tier": risk_tier,
            }
        )
    return {"vendors": out}


@router.get("/erp/gl-entries")
def list_gl_entries(db: Session = Depends(get_db)) -> dict[str, Any]:
    entries = db.scalars(select(ErpGlEntry).order_by(ErpGlEntry.id.desc())).all()
    return {
        "entries": [
            {
                "id": e.id,
                "case_id": e.case_id,
                "journal_number": e.journal_number,
                "debit_account": e.debit_account,
                "credit_account": e.credit_account,
                "amount": str(e.amount),
                "discount_captured": str(e.discount_captured),
                "payment_schedule_date": e.payment_schedule_date.isoformat() if e.payment_schedule_date else None,
                "payload": e.payload_json,
                "posted_at": e.posted_at.isoformat(),
            }
            for e in entries
        ]
    }


@router.get("/reports/boardroom-brief")
def export_boardroom_brief(
    format: str = Query(default="json"),
    db: Session = Depends(get_db),
):
    brief = build_boardroom_brief(db)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    fmt = format.lower().strip()

    if fmt == "pdf":
        pdf_bytes = render_brief_pdf(brief)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="VeriLedger_Boardroom_Brief_{ts}.pdf"'
            },
        )
    if fmt in ("md", "markdown"):
        md_text = brief["markdown"]
        return Response(
            content=md_text.encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="VeriLedger_Boardroom_Brief_{ts}.md"'
            },
        )
    if fmt == "csv":
        csv_text = render_brief_csv(brief)
        return Response(
            content=csv_text.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="VeriLedger_Boardroom_Brief_{ts}.csv"'
            },
        )
    return serialize_brief_json(brief)


@router.post("/reports/boardroom-brief/email")
def email_boardroom_brief(
    req: BoardroomBriefEmailRequest | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    target = (
        (req.recipient_email if req else None) or ""
    ).strip() or (settings.sandbox_recipient_email or "").strip() or (settings.smtp_user or "").strip()

    if not target:
        return {
            "ok": False,
            "error": "No recipient email specified. Enter a recipient email or configure Judge Sandbox Email in /inbox Settings.",
        }

    brief = build_boardroom_brief(db)
    pdf_bytes = render_brief_pdf(brief)
    md_text = brief["markdown"]
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    pdf_filename = f"VeriLedger_Boardroom_Brief_{ts}.pdf"
    m = brief["metrics"]

    subject = (
        f"[VeriLedger Boardroom Brief] {m['total_cases_processed']} Cases · "
        f"Risk Exposure ${m['total_risk_exposure_dec']} · Seal {m['run_integrity_sha256'][:12]}"
    )

    exc_rows_html = "".join(
        (
            f"<li><strong>#{it['urgency_rank']} [{html_lib.escape(it['severity'])}] {html_lib.escape(it['case_number'])}</strong> — "
            f"{html_lib.escape(it['vendor_name'])} (Impact: ${html_lib.escape(it['financial_impact'])})<br/>"
            f"<span style='font-size:12px;color:#475569;'>{html_lib.escape(it['citations']['policy_citation'])}</span></li>"
        )
        for it in brief["top_3_urgent_exceptions"]
    )
    html_body = (
        "<!doctype html><html><body style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;padding:20px;color:#0f172a;'>"
        "<div style='max-width:640px;margin:0 auto;border:1px solid #e2e8f0;border-radius:12px;padding:24px;'>"
        "<h2 style='margin:0 0 8px;'>VeriLedger AP — Executive Boardroom Brief</h2>"
        f"<p style='font-size:12px;color:#64748b;'>Run Integrity SHA-256: <code>{html_lib.escape(m['run_integrity_sha256'])}</code></p>"
        f"<p style='font-size:13px;'><strong>Total Billed:</strong> ${html_lib.escape(m['total_billed_value_dec'])} | "
        f"<strong>Overbill &amp; Fraud Stopped:</strong> ${html_lib.escape(m['overbilling_prevented_dec'])} / ${html_lib.escape(m['fraud_prevented_dec'])} | "
        f"<strong>Touchless Rate:</strong> {m['touchless_rate_pct']}%</p>"
        + (f"<h3>Top Urgent Exceptions</h3><ul>{exc_rows_html}</ul>" if exc_rows_html else "")
        + "<p style='font-size:12px;color:#475569;'>Full Executive Brief PDF with cropped visual bounding-box proofs is attached.</p>"
        + "</div></body></html>"
    )

    if is_smtp_configured():
        email_msg = build_outbound_email_message(
            to_addr=target,
            subject=subject,
            body=md_text,
            html_body=html_body,
            message_id_header=generate_message_id("BRIEF"),
            attachment_bytes=pdf_bytes,
            attachment_filename=pdf_filename,
            attachment_mime="application/pdf",
        )
        try:
            with smtplib.SMTP(settings.smtp_host.strip(), int(settings.smtp_port), timeout=15) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(settings.smtp_user.strip(), settings.smtp_pass)
                server.send_message(email_msg)
            delivery_mode = "SANDBOX_REDIRECT" if (settings.sandbox_recipient_email or "").strip() == target else "LIVE_SMTP"
        except Exception as exc:
            return {"ok": False, "error": f"SMTP send failed: {exc}"}
    else:
        delivery_mode = "SANDBOX_REDIRECT" if (settings.sandbox_recipient_email or "").strip() == target else "SIMULATED"

    record_audit_event(
        db,
        step_name="BOARDROOM_BRIEF_EMAILED",
        message=f"Dispatched Executive Boardroom Brief ({pdf_filename}) to {target} ({delivery_mode}).",
        actor="HUMAN",
        payload={"recipient": target, "delivery_mode": delivery_mode, "run_integrity_sha256": m["run_integrity_sha256"]},
    )
    db.commit()

    return {
        "ok": True,
        "recipient": target,
        "delivery_mode": delivery_mode,
        "filename": pdf_filename,
        "message": (
            f"Executive Boardroom Brief sent via {delivery_mode} to {target}."
            if is_smtp_configured()
            else f"Executive Brief generated for {target} (Local mode — configure SMTP in /inbox Settings to transmit live email)."
        ),
    }
