import asyncio
import json
import threading
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.db.models import AuditEvent, ReconciliationCase


VALID_STATES = {
    "INGESTED",
    "EXTRACTED",
    "LINKED",
    "MATCHING",
    "AUTO_APPROVED",
    "INVESTIGATING",
    "DISPUTED",
    "QUARANTINED",
    "RESOLVED",
    "REJECTED",
}

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "INGESTED": {"EXTRACTED", "INVESTIGATING", "QUARANTINED"},
    "EXTRACTED": {"LINKED", "INVESTIGATING", "QUARANTINED"},
    "LINKED": {"MATCHING", "INVESTIGATING", "QUARANTINED"},
    "MATCHING": {"AUTO_APPROVED", "INVESTIGATING", "DISPUTED", "QUARANTINED", "RESOLVED"},
    "INVESTIGATING": {"LINKED", "MATCHING", "AUTO_APPROVED", "DISPUTED", "QUARANTINED"},
    "DISPUTED": {"LINKED", "MATCHING", "RESOLVED", "AUTO_APPROVED", "QUARANTINED", "REJECTED"},
    "QUARANTINED": {"LINKED", "MATCHING", "AUTO_APPROVED", "DISPUTED", "REJECTED", "RESOLVED"},
    "RESOLVED": {"LINKED", "MATCHING", "AUTO_APPROVED"},
    "AUTO_APPROVED": {"LINKED", "MATCHING", "QUARANTINED", "INVESTIGATING"},
    "REJECTED": set(),
}


class SSEEventBus:
    """Thread-safe broadcast bus delivering trace & case events to SSE subscribers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[str]]] = []

    def subscribe(self, loop: asyncio.AbstractEventLoop) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=256)
        with self._lock:
            self._subscribers.append((loop, q))
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        with self._lock:
            self._subscribers = [(lp, sq) for lp, sq in self._subscribers if sq is not q]

    def publish(self, event_type: str, data: dict[str, Any]) -> None:
        payload = json.dumps({"event_type": event_type, **data}, default=str)
        with self._lock:
            subs = list(self._subscribers)
        for loop, q in subs:
            if loop.is_closed():
                continue
            try:
                loop.call_soon_threadsafe(self._safe_put, q, payload)
            except RuntimeError:
                continue

    @staticmethod
    def _safe_put(q: asyncio.Queue[str], payload: str) -> None:
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            q.put_nowait(payload)
        except asyncio.QueueFull:
            pass


event_bus = SSEEventBus()


def record_audit_event(
    db: Session,
    *,
    step_name: str,
    message: str,
    case_id: int | None = None,
    case_number: str | None = None,
    document_id: int | None = None,
    from_state: str | None = None,
    to_state: str | None = None,
    actor: str = "BOT",
    payload: dict[str, Any] | None = None,
    document_sha256: str | None = None,
    duration_ms: int = 0,
    event_type: str = "trace_event",
) -> AuditEvent:
    ev = AuditEvent(
        case_id=case_id,
        document_id=document_id,
        step_name=step_name,
        from_state=from_state,
        to_state=to_state,
        actor=actor,
        message=message,
        payload_json=payload or {},
        document_sha256=document_sha256,
        duration_ms=duration_ms,
    )
    db.add(ev)
    db.flush()

    event_bus.publish(
        event_type,
        {
            "id": ev.id,
            "case_id": case_id,
            "case_number": case_number,
            "document_id": document_id,
            "step_name": step_name,
            "from_state": from_state,
            "to_state": to_state,
            "actor": actor,
            "message": message,
            "document_sha256": document_sha256,
            "duration_ms": duration_ms,
            "payload": payload or {},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    )
    return ev


def transition_case_state(
    db: Session,
    case: ReconciliationCase,
    to_state: str,
    *,
    step_name: str,
    message: str,
    actor: str = "BOT",
    payload: dict[str, Any] | None = None,
    document_sha256: str | None = None,
    duration_ms: int = 0,
) -> None:
    if to_state not in VALID_STATES:
        raise ValueError(f"Unknown state: {to_state}")
    prev_state = case.status
    if prev_state != to_state:
        allowed = ALLOWED_TRANSITIONS.get(prev_state, set())
        if to_state not in allowed:
            raise ValueError(f"Illegal state transition {prev_state} -> {to_state}")
        case.status = to_state
        db.flush()

    record_audit_event(
        db,
        step_name=step_name,
        message=message,
        case_id=case.id,
        case_number=case.case_number,
        document_id=case.invoice_document_id,
        from_state=prev_state,
        to_state=to_state,
        actor=actor,
        payload=payload,
        document_sha256=document_sha256,
        duration_ms=duration_ms,
        event_type="case_updated" if prev_state != to_state else "trace_event",
    )
