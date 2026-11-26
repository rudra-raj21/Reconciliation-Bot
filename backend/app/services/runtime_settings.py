from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import RuntimeSetting


_PERSISTED_FIELDS: tuple[tuple[str, type], ...] = (
    ("sandbox_recipient_email", str),
    ("smtp_host", str),
    ("smtp_port", int),
    ("smtp_user", str),
    ("smtp_pass", str),
    ("smtp_from", str),
    ("imap_host", str),
    ("imap_port", int),
    ("imap_user", str),
    ("imap_pass", str),
    ("imap_poll_interval_sec", int),
    ("slack_webhook_url", str),
    ("auto_send_dispute_threshold_dec", Decimal),
    ("app_public_url", str),
)


def load_runtime_settings(db: Session) -> None:
    """Hydrate in-memory `settings` from persisted SQLite `runtime_settings` rows."""
    rows = db.scalars(select(RuntimeSetting)).all()
    by_key = {r.key: r.value for r in rows}
    for key, typ in _PERSISTED_FIELDS:
        if key not in by_key:
            continue
        raw = by_key[key]
        if typ is int:
            try:
                setattr(settings, key, int(raw))
            except (TypeError, ValueError):
                pass
        elif typ is Decimal:
            try:
                setattr(settings, key, Decimal(raw))
            except Exception:
                pass
        else:
            setattr(settings, key, raw)


def save_runtime_settings(db: Session, updates: dict[str, Any]) -> None:
    """Apply updates to `settings` in memory and persist into SQLite `runtime_settings`."""
    allowed = {k for k, _ in _PERSISTED_FIELDS}
    for key, val in updates.items():
        if key not in allowed or val is None:
            continue
        # Only overwrite passwords if a non-empty new password string is sent
        if key in ("smtp_pass", "imap_pass") and str(val).strip() == "":
            continue

        if key in ("smtp_port", "imap_port", "imap_poll_interval_sec"):
            parsed = int(val)
            setattr(settings, key, parsed)
            stored_val = str(parsed)
        elif key == "auto_send_dispute_threshold_dec":
            parsed_dec = Decimal(str(val))
            setattr(settings, key, parsed_dec)
            stored_val = str(parsed_dec)
        else:
            cleaned = str(val).strip()
            if key == "app_public_url" and cleaned:
                cleaned = cleaned.rstrip("/")
            setattr(settings, key, cleaned)
            stored_val = cleaned

        row = db.get(RuntimeSetting, key)
        if not row:
            row = RuntimeSetting(key=key, value=stored_val)
            db.add(row)
        else:
            row.value = stored_val
    db.commit()
