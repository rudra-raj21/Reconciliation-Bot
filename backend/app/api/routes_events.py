import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AuditEvent
from app.db.session import get_db
from app.services.audit_exporter import build_audit_pack_json, build_audit_pack_pdf
from app.services.state_machine import event_bus


router = APIRouter(prefix="/api/v1", tags=["events"])


@router.get("/audit-events")
def list_recent_audit_events(
    limit: int = Query(default=60, le=200),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    events = db.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit)).all()
    return {
        "events": [
            {
                "id": ev.id,
                "case_id": ev.case_id,
                "document_id": ev.document_id,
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
            for ev in reversed(events)
        ]
    }


@router.get("/cases/{case_id}/audit-pack")
def export_audit_pack(
    case_id: int,
    format: str = Query(default="json"),
    db: Session = Depends(get_db),
):
    try:
        if format.lower() == "pdf":
            pdf_bytes = build_audit_pack_pdf(db, case_id)
            return Response(
                content=pdf_bytes,
                media_type="application/pdf",
                headers={"Content-Disposition": f'attachment; filename="audit_pack_case_{case_id}.pdf"'},
            )
        pack = build_audit_pack_json(db, case_id)
        return Response(
            content=json.dumps(pack, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="audit_pack_case_{case_id}.json"'},
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/events/stream")
async def stream_events(request: Request) -> StreamingResponse:
    loop = asyncio.get_running_loop()
    queue = event_bus.subscribe(loop)

    async def event_generator():
        try:
            yield 'event: connected\ndata: {"status":"ok"}\n\n'
            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {payload}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            event_bus.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
