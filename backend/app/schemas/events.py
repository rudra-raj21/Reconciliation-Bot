from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class TraceEventPayload(BaseModel):
    event_type: str  # trace_event | case_updated | roi_updated | inbox_message
    case_id: int | None = None
    case_number: str | None = None
    document_id: int | None = None
    step_name: str
    from_state: str | None = None
    to_state: str | None = None
    actor: str = "BOT"
    message: str
    document_sha256: str | None = None
    duration_ms: int = 0
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime
