import asyncio
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import InboxMessage, ReconciliationCase
from app.db.session import SessionLocal
from app.services.email_transport import send_case_email
from app.services.erp_ledger import broadcast_roi_update
from app.services.state_machine import record_audit_event


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def run_sla_check(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    """Check outbound messages past sla_due_at and escalate urgent discounts (< 48h)."""
    current = now or _utcnow()
    today = current.date()

    overdue_msgs = db.scalars(
        select(InboxMessage).where(
            InboxMessage.direction == "OUTBOUND",
            InboxMessage.status == "SENT",
            InboxMessage.approval_status.in_(["AUTO_SENT", "APPROVED_SENT"]),
            InboxMessage.sla_due_at.is_not(None),
        )
    ).all()

    checked_count = 0
    escalated: list[dict[str, Any]] = []

    for msg in overdue_msgs:
        if msg.sla_due_at is None:
            continue
        checked_count += 1
        if _ensure_utc(msg.sla_due_at) > current:
            continue

        case = db.get(ReconciliationCase, msg.case_id)
        if not case or case.status in ("AUTO_APPROVED", "REJECTED", "RESOLVED"):
            continue

        msg.escalation_count += 1
        msg.sla_due_at = current + timedelta(hours=24)

        urgent_discount = False
        if case.discount_deadline is not None:
            days_left = (case.discount_deadline - today).days
            if days_left <= 2:
                urgent_discount = True

        prefix = "[URGENT: 2/10 Discount Expiring < 48h]" if urgent_discount else "[SLA Follow-Up]"
        reminder_subj = f"{prefix} Reminder #{msg.escalation_count}: {msg.subject}"
        reminder_body = (
            f"Automated AP SLA Follow-Up (#{msg.escalation_count}) for {case.case_number}:\n\n"
            f"We have not yet received a response to our earlier request sent to {msg.recipient_address}.\n"
            + (
                f"URGENT: Early-payment discount deadline ({case.discount_deadline.isoformat()}) is within 48 hours "
                f"(${case.discount_eligible_amount:,.2f} savings at risk).\n"
                if urgent_discount and case.discount_deadline
                else ""
            )
            + f"Please respond at your earliest convenience with [CASE-{case.case_number}] in the subject."
        )

        reminder_msg = send_case_email(
            db,
            case=case,
            recipient_type=msg.recipient_type,
            recipient_address=msg.recipient_address,
            subject=reminder_subj,
            body=reminder_body,
            citations=msg.citations_json,
            auto_tiered=False,
            actor="BOT",
        )
        reminder_msg.escalation_count = msg.escalation_count

        record_audit_event(
            db,
            step_name="SLA_ESCALATION_TRIGGERED",
            message=(
                f"SLA check triggered {'URGENT discount ' if urgent_discount else ''}follow-up #{msg.escalation_count} "
                f"for {case.case_number} (sent to {msg.recipient_address})."
            ),
            case_id=case.id,
            case_number=case.case_number,
            actor="BOT",
            payload={
                "original_message_id": msg.id,
                "reminder_message_id": reminder_msg.id,
                "urgent_discount": urgent_discount,
                "escalation_count": msg.escalation_count,
            },
        )
        escalated.append(
            {
                "case_id": case.id,
                "case_number": case.case_number,
                "original_message_id": msg.id,
                "reminder_message_id": reminder_msg.id,
                "urgent_discount": urgent_discount,
                "escalation_count": msg.escalation_count,
            }
        )

    db.commit()
    if escalated:
        broadcast_roi_update(db)

    return {
        "checked_count": checked_count,
        "escalated_count": len(escalated),
        "escalations": escalated,
    }


async def run_sla_worker_loop(stop_event: asyncio.Event, interval_sec: int = 300) -> None:
    """Periodic background SLA monitor."""
    while not stop_event.is_set():
        try:
            with SessionLocal() as db:
                await asyncio.to_thread(run_sla_check, db)
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_sec)
        except asyncio.TimeoutError:
            continue
