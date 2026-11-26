import io
from typing import Any

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AuditEvent, CaseLinkedDocument, Document, ReconciliationCase


def build_audit_pack_json(db: Session, case_id: int) -> dict[str, Any]:
    case = db.get(ReconciliationCase, case_id)
    if not case:
        raise ValueError(f"Case {case_id} not found")

    links = db.scalars(select(CaseLinkedDocument).where(CaseLinkedDocument.case_id == case.id)).all()
    doc_ids = {lk.document_id for lk in links}
    docs = db.scalars(select(Document).where(Document.id.in_(doc_ids))).all() if doc_ids else []
    events = db.scalars(
        select(AuditEvent).where(AuditEvent.case_id == case.id).order_by(AuditEvent.id.asc())
    ).all()

    return {
        "case_number": case.case_number,
        "status": case.status,
        "linking_method": case.linking_method,
        "original_billed_total": str(case.original_billed_total),
        "credit_adjusted_total": str(case.credit_adjusted_total),
        "net_payable_amount": str(case.net_payable_amount),
        "overbill_prevented_amount": str(case.overbill_prevented_amount),
        "fraud_prevented_amount": str(case.fraud_prevented_amount),
        "root_cause_summary": case.root_cause_summary,
        "documents": [
            {
                "id": d.id,
                "doc_type": d.doc_type,
                "doc_number": d.doc_number,
                "sha256_hash": d.sha256_hash,
                "grand_total": str(d.grand_total),
            }
            for d in docs
        ],
        "discrepancies": case.discrepancies_json,
        "line_alignments": case.line_alignments_json,
        "audit_timeline": [
            {
                "id": e.id,
                "step_name": e.step_name,
                "from_state": e.from_state,
                "to_state": e.to_state,
                "actor": e.actor,
                "message": e.message,
                "document_sha256": e.document_sha256,
                "duration_ms": e.duration_ms,
                "created_at": e.created_at.isoformat(),
            }
            for e in events
        ],
    }


def build_audit_pack_pdf(db: Session, case_id: int) -> bytes:
    pack = build_audit_pack_json(db, case_id)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    w, h = letter
    y = h - 48

    c.setFont("Helvetica-Bold", 15)
    c.drawString(42, y, f"Immutable AP Reconciliation Audit Pack — {pack['case_number']}")
    y -= 22
    c.setFont("Helvetica", 10)
    c.drawString(42, y, f"Final Status: {pack['status']} | Linking: {pack['linking_method']} | Net Payable: ${pack['net_payable_amount']}")
    y -= 18
    c.drawString(42, y, f"Summary: {pack['root_cause_summary'][:95]}")
    y -= 24

    c.setFont("Helvetica-Bold", 11)
    c.drawString(42, y, "Cryptographic Document Hashes (SHA-256)")
    y -= 16
    c.setFont("Helvetica", 8.5)
    for d in pack["documents"]:
        c.drawString(48, y, f"{d['doc_type']} {d['doc_number']} (${d['grand_total']}) — {d['sha256_hash']}")
        y -= 14

    y -= 10
    c.setFont("Helvetica-Bold", 11)
    c.drawString(42, y, "Agent Execution & State Transition Log")
    y -= 16
    c.setFont("Helvetica", 8.5)
    for ev in pack["audit_timeline"]:
        if y < 60:
            c.showPage()
            y = h - 48
            c.setFont("Helvetica", 8.5)
        c.drawString(48, y, f"[{ev['created_at']}] {ev['step_name']} ({ev['from_state']} -> {ev['to_state']}) [{ev['actor']}]")
        y -= 12
        c.drawString(58, y, ev["message"][:100])
        y -= 14

    c.showPage()
    c.save()
    return buf.getvalue()
