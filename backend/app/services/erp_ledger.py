from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Document, ErpGlEntry, ReconciliationCase, Vendor
from app.services.state_machine import event_bus, record_audit_event


def upsert_gl_entry_for_case(db: Session, case: ReconciliationCase) -> ErpGlEntry:
    """Enforce exactly one ErpGlEntry per case_id, updating amounts idempotently."""
    entry = db.scalar(select(ErpGlEntry).where(ErpGlEntry.case_id == case.id))
    net_after_discount = max(
        Decimal("0.0000"),
        (case.net_payable_amount - case.discount_eligible_amount).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP),
    )
    inv = db.get(Document, case.invoice_document_id)
    vendor = db.get(Vendor, case.vendor_id) if case.vendor_id else None
    sched_date = case.discount_deadline or (inv.due_date if inv else None) or date.today()

    payload: dict[str, Any] = {
        "case_number": case.case_number,
        "invoice_number": inv.doc_number if inv else None,
        "vendor_name": vendor.name if vendor else (inv.vendor_name_raw if inv else "Unknown"),
        "gross_net_payable": str(case.net_payable_amount),
        "discount_captured": str(case.discount_eligible_amount),
        "scheduled_cash_outflow": str(net_after_discount),
        "credit_adjusted_total": str(case.credit_adjusted_total),
    }

    if not entry:
        entry = ErpGlEntry(
            case_id=case.id,
            journal_number=f"GL-{case.case_number}",
            debit_account="2000-AP-TRADE",
            credit_account="1010-CASH-CLEARING",
            amount=case.net_payable_amount,
            discount_captured=case.discount_eligible_amount,
            payment_schedule_date=sched_date,
            payload_json=payload,
        )
        db.add(entry)
        db.flush()
        record_audit_event(
            db,
            step_name="ERP_GL_POSTED",
            message=f"Posted ERP Journal {entry.journal_number}: Debit AP ${case.net_payable_amount:,.2f} / Discount ${case.discount_eligible_amount:,.2f}.",
            case_id=case.id,
            case_number=case.case_number,
            document_id=case.invoice_document_id,
            actor="BOT",
            payload=payload,
        )
    else:
        entry.amount = case.net_payable_amount
        entry.discount_captured = case.discount_eligible_amount
        entry.payment_schedule_date = sched_date
        entry.payload_json = payload
        db.flush()

    return entry


def void_gl_entry_for_case(
    db: Session,
    case: ReconciliationCase,
    reason: str = "Case demoted or held by reconciliation policy",
) -> bool:
    """Remove/void any previously posted ErpGlEntry when an AUTO_APPROVED case is demoted."""
    entry = db.scalar(select(ErpGlEntry).where(ErpGlEntry.case_id == case.id))
    if not entry:
        return False
    journal_num = entry.journal_number
    amount = entry.amount
    db.delete(entry)
    db.flush()
    record_audit_event(
        db,
        step_name="ERP_GL_VOIDED",
        message=f"Voided ERP Journal {journal_num} (${amount:,.2f}): {reason}",
        case_id=case.id,
        case_number=case.case_number,
        document_id=case.invoice_document_id,
        actor="POLICY_ENGINE",
        payload={"journal_number": journal_num, "voided_amount": str(amount), "reason": reason},
    )
    return True


def compute_roi_metrics(db: Session) -> dict[str, Any]:
    """Compute executive ROI metrics excluding historical seed baselines."""
    cases = db.scalars(
        select(ReconciliationCase).where(
            (ReconciliationCase.scenario_tag.is_(None))
            | (ReconciliationCase.scenario_tag != "scenario_4_seed")
        )
    ).all()

    total_cases = len(cases)
    auto_approved = [c for c in cases if c.status == "AUTO_APPROVED"]
    touchless_rate = (
        round((len(auto_approved) / total_cases) * 100.0, 1) if total_cases > 0 else 0.0
    )

    overbill_prevented = sum((c.overbill_prevented_amount for c in cases), Decimal("0.0000"))
    fraud_prevented = sum((c.fraud_prevented_amount for c in cases), Decimal("0.0000"))
    discounts_captured = sum((c.discount_eligible_amount for c in auto_approved), Decimal("0.0000"))
    total_processed_value = sum((c.original_billed_total for c in cases), Decimal("0.0000"))

    counts_by_status: dict[str, int] = {}
    for c in cases:
        counts_by_status[c.status] = counts_by_status.get(c.status, 0) + 1

    roi = {
        "total_cases": total_cases,
        "auto_approved_count": len(auto_approved),
        "touchless_rate_pct": touchless_rate,
        "overbilling_prevented": str(overbill_prevented.quantize(Decimal("0.01"))),
        "fraud_prevented": str(fraud_prevented.quantize(Decimal("0.01"))),
        "overbilling_and_fraud_prevented": str((overbill_prevented + fraud_prevented).quantize(Decimal("0.01"))),
        "discounts_captured": str(discounts_captured.quantize(Decimal("0.01"))),
        "total_processed_value": str(total_processed_value.quantize(Decimal("0.01"))),
        "counts_by_status": counts_by_status,
    }
    return roi


def broadcast_roi_update(db: Session) -> dict[str, Any]:
    roi = compute_roi_metrics(db)
    event_bus.publish("roi_updated", roi)
    return roi


def get_discount_optimizer_queue(db: Session) -> list[dict[str, Any]]:
    """Rank verified AUTO_APPROVED invoices with early-payment terms by annualized yield % & urgency."""
    cases = db.scalars(
        select(ReconciliationCase).where(
            ReconciliationCase.status == "AUTO_APPROVED",
            ReconciliationCase.discount_eligible_amount > Decimal("0"),
            (ReconciliationCase.scenario_tag.is_(None))
            | (ReconciliationCase.scenario_tag != "scenario_4_seed"),
        )
    ).all()

    today = date.today()
    items: list[dict[str, Any]] = []
    for c in cases:
        inv = db.get(Document, c.invoice_document_id)
        vendor = db.get(Vendor, c.vendor_id) if c.vendor_id else None
        days_remaining = (c.discount_deadline - today).days if c.discount_deadline else None
        items.append(
            {
                "case_id": c.id,
                "case_number": c.case_number,
                "invoice_number": inv.doc_number if inv else c.case_number,
                "vendor_name": vendor.name if vendor else (inv.vendor_name_raw if inv else "Unknown"),
                "payment_terms": inv.payment_terms if inv else None,
                "net_payable": str(c.net_payable_amount.quantize(Decimal("0.01"))),
                "discount_amount": str(c.discount_eligible_amount.quantize(Decimal("0.01"))),
                "net_if_paid_early": str(
                    (c.net_payable_amount - c.discount_eligible_amount).quantize(Decimal("0.01"))
                ),
                "discount_deadline": c.discount_deadline.isoformat() if c.discount_deadline else None,
                "days_remaining": days_remaining,
                "annualized_yield_pct": str(c.annualized_yield_pct or Decimal("0.00")),
            }
        )

    items.sort(
        key=lambda x: (
            -Decimal(x["annualized_yield_pct"]),
            x["days_remaining"] if x["days_remaining"] is not None else 9999,
        )
    )
    return items
