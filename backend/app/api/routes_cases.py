from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.routes_documents import serialize_document
from app.db.models import (
    AuditEvent,
    CaseLinkedDocument,
    Document,
    ErpGlEntry,
    PoLineLedger,
    ReconciliationCase,
    Vendor,
)
from app.db.session import get_db
from app.schemas.reconciliation import OverrideRequest, RejectRequest
from app.services.dispute_service import (
    apply_human_override,
    apply_human_reject,
    create_or_get_dispute_message,
)
from app.services.erp_ledger import broadcast_roi_update
from app.services.reconciliation_engine import init_po_ledger, reconcile_invoice_case
from app.services.state_machine import record_audit_event, transition_case_state


class LinkDocumentRequest(BaseModel):
    document_id: int
    role: Literal["PO", "GRN"]


router = APIRouter(prefix="/api/v1/cases", tags=["cases"])


def _serialize_case_summary(db: Session, case: ReconciliationCase) -> dict[str, Any]:
    inv = db.get(Document, case.invoice_document_id)
    po = db.get(Document, case.po_document_id) if case.po_document_id else None
    vendor = db.get(Vendor, case.vendor_id) if case.vendor_id else None
    return {
        "id": case.id,
        "case_number": case.case_number,
        "status": case.status,
        "linking_method": case.linking_method,
        "scenario_tag": case.scenario_tag,
        "invoice_number": inv.doc_number if inv else None,
        "po_number": po.doc_number if po else (inv.po_number_ref if inv else None),
        "po_number_ref_searched": inv.po_number_ref if inv else None,
        "vendor_id": case.vendor_id,
        "vendor_name": vendor.name if vendor else (inv.vendor_name_raw if inv else "Unknown"),
        "vendor_tier": vendor.tier if vendor else "STANDARD",
        "vendor_risk_score": str(vendor.risk_score) if vendor else "0.00",
        "original_billed_total": str(case.original_billed_total),
        "credit_adjusted_total": str(case.credit_adjusted_total),
        "net_payable_amount": str(case.net_payable_amount),
        "variance_amount": str(case.variance_amount),
        "overbill_prevented_amount": str(case.overbill_prevented_amount),
        "fraud_prevented_amount": str(case.fraud_prevented_amount),
        "discount_eligible_amount": str(case.discount_eligible_amount),
        "discount_deadline": case.discount_deadline.isoformat() if case.discount_deadline else None,
        "annualized_yield_pct": str(case.annualized_yield_pct) if case.annualized_yield_pct is not None else None,
        "root_cause_summary": case.root_cause_summary,
        "discrepancy_count": len(case.discrepancies_json or []),
        "discrepancies": case.discrepancies_json or [],
        "created_at": case.created_at.isoformat(),
        "updated_at": case.updated_at.isoformat(),
    }


@router.get("")
def list_cases(
    status: str | None = Query(default=None),
    include_historical: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(ReconciliationCase).order_by(ReconciliationCase.id.desc())
    if not include_historical:
        stmt = stmt.where(
            (ReconciliationCase.scenario_tag.is_(None))
            | (ReconciliationCase.scenario_tag != "scenario_4_seed")
        )
    if status:
        stmt = stmt.where(ReconciliationCase.status == status)
    cases = db.scalars(stmt).all()
    return {"cases": [_serialize_case_summary(db, c) for c in cases]}


@router.get("/{case_id}")
def get_case_detail(case_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    case = db.get(ReconciliationCase, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")

    summary = _serialize_case_summary(db, case)
    links = db.scalars(select(CaseLinkedDocument).where(CaseLinkedDocument.case_id == case.id)).all()
    docs_by_role: dict[str, list[dict[str, Any]]] = {"PO": [], "GRN": [], "INVOICE": [], "CREDIT_NOTE": []}
    for lk in links:
        doc = db.get(Document, lk.document_id)
        if doc:
            d_json = serialize_document(doc)
            d_json["link_confidence"] = str(lk.link_confidence)
            d_json["link_reason"] = lk.link_reason
            docs_by_role.setdefault(lk.role, []).append(d_json)

    ledgers = []
    if case.po_document_id:
        lg_rows = db.scalars(select(PoLineLedger).where(PoLineLedger.po_document_id == case.po_document_id)).all()
        ledgers = [
            {
                "id": lg.id,
                "po_line_id": lg.po_line_id,
                "sku": lg.sku,
                "ordered_qty": str(lg.ordered_qty),
                "cumulative_received_qty": str(lg.cumulative_received_qty),
                "cumulative_accepted_qty": str(lg.cumulative_accepted_qty),
                "cumulative_rejected_qty": str(lg.cumulative_rejected_qty),
                "cumulative_billed_qty": str(lg.cumulative_billed_qty),
                "cumulative_credited_qty": str(lg.cumulative_credited_qty),
                "po_unit_price": str(lg.po_unit_price),
            }
            for lg in lg_rows
        ]

    events = db.scalars(
        select(AuditEvent).where(AuditEvent.case_id == case.id).order_by(AuditEvent.id.asc())
    ).all()
    gl = db.scalar(select(ErpGlEntry).where(ErpGlEntry.case_id == case.id))
    vendor = db.get(Vendor, case.vendor_id) if case.vendor_id else None

    return {
        **summary,
        "override_reason": case.override_reason,
        "vendor": {
            "id": vendor.id,
            "vendor_code": vendor.vendor_code,
            "name": vendor.name,
            "tier": vendor.tier,
            "bank_account_number": vendor.bank_account_number,
            "risk_score": str(vendor.risk_score),
            "historical_invoice_count": vendor.historical_invoice_count,
            "historical_discrepancy_count": vendor.historical_discrepancy_count,
        }
        if vendor
        else None,
        "documents": docs_by_role,
        "po_ledger": ledgers,
        "line_alignments": case.line_alignments_json or [],
        "gl_entry": {
            "journal_number": gl.journal_number,
            "debit_account": gl.debit_account,
            "credit_account": gl.credit_account,
            "amount": str(gl.amount),
            "discount_captured": str(gl.discount_captured),
            "payment_schedule_date": gl.payment_schedule_date.isoformat() if gl.payment_schedule_date else None,
        }
        if gl
        else None,
        "audit_events": [
            {
                "id": ev.id,
                "step_name": ev.step_name,
                "from_state": ev.from_state,
                "to_state": ev.to_state,
                "actor": ev.actor,
                "message": ev.message,
                "document_sha256": ev.document_sha256,
                "duration_ms": ev.duration_ms,
                "payload": ev.payload_json,
                "created_at": ev.created_at.isoformat(),
            }
            for ev in events
        ],
    }


@router.post("/{case_id}/override")
def override_case(case_id: int, req: OverrideRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    case = db.get(ReconciliationCase, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    updated = apply_human_override(db, case, req.reason, req.approver)
    return _serialize_case_summary(db, updated)


@router.post("/{case_id}/request-credit-note")
def request_credit_note(case_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    case = db.get(ReconciliationCase, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    msg = create_or_get_dispute_message(db, case)
    if case.status != "DISPUTED":
        transition_case_state(
            db,
            case,
            "DISPUTED",
            step_name="HUMAN_REQUESTED_CREDIT_NOTE",
            message=f"AP Controller dispatched Credit Note request to {msg.recipient_address}.",
            actor="HUMAN",
        )
    db.commit()
    broadcast_roi_update(db)
    return {"case_id": case.id, "status": case.status, "message_id": msg.id}


@router.post("/{case_id}/reject")
def reject_case(case_id: int, req: RejectRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    case = db.get(ReconciliationCase, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    updated = apply_human_reject(db, case, req.reason, req.reviewer)
    return _serialize_case_summary(db, updated)


@router.post("/{case_id}/link-document")
def manual_link_document(
    case_id: int,
    req: LinkDocumentRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    case = db.get(ReconciliationCase, case_id)
    if not case:
        raise HTTPException(status_code=404, detail="Case not found")
    doc = db.get(Document, req.document_id)
    if not doc or doc.doc_type != req.role:
        raise HTTPException(status_code=400, detail=f"Document {req.document_id} is not a {req.role}")

    if req.role == "PO":
        # Replace any previous manual PO link
        prev_links = db.scalars(
            select(CaseLinkedDocument).where(
                CaseLinkedDocument.case_id == case.id,
                CaseLinkedDocument.role == "PO",
            )
        ).all()
        for lk in prev_links:
            db.delete(lk)
        case.po_document_id = doc.id
        init_po_ledger(db, doc)

    existing = db.scalar(
        select(CaseLinkedDocument).where(
            CaseLinkedDocument.case_id == case.id,
            CaseLinkedDocument.document_id == doc.id,
            CaseLinkedDocument.role == req.role,
        )
    )
    if not existing:
        existing = CaseLinkedDocument(
            case_id=case.id,
            document_id=doc.id,
            role=req.role,
        )
        db.add(existing)
    existing.link_confidence = Decimal("1.000")
    existing.link_reason = f"Manual link by AP Controller ({doc.doc_number})"
    db.flush()

    record_audit_event(
        db,
        step_name="MANUAL_DOCUMENT_LINKED",
        message=f"AP Controller manually linked {req.role} {doc.doc_number} to {case.case_number}.",
        case_id=case.id,
        case_number=case.case_number,
        document_id=doc.id,
        actor="HUMAN",
        document_sha256=doc.sha256_hash,
    )

    inv = db.get(Document, case.invoice_document_id)
    if inv:
        reconcile_invoice_case(db, inv, actor="HUMAN")
    return get_case_detail(case_id, db)
