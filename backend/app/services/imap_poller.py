import asyncio
import email
import hashlib
import imaplib
import re
from datetime import datetime, timedelta, timezone
from email.policy import default as email_policy
from email.utils import parsedate_to_datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import ProcessedEmail
from app.db.session import SessionLocal
from app.services.email_harvester import harvest_document_emails
from app.services.email_transport import process_inbound_email, resolve_case_for_inbound


_ALLOWED_ATTACHMENT_EXTS = {".pdf", ".png", ".jpg", ".jpeg"}
_UID_RE = re.compile(rb"UID\s+(\d+)", re.I)


def is_imap_configured() -> bool:
    return bool(
        (settings.imap_host or "").strip()
        and (settings.imap_user or "").strip()
        and (settings.imap_pass or "").strip()
    )


def _extract_body_and_attachments(msg: email.message.EmailMessage) -> tuple[str, list[dict[str, Any]]]:
    plain_parts: list[str] = []
    attachments: list[dict[str, Any]] = []

    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get_content_disposition() or "").lower()
            ctype = str(part.get_content_type() or "").lower()
            filename = part.get_filename()
            if filename or disp == "attachment":
                payload = part.get_payload(decode=True)
                if payload:
                    ext = f".{filename.rsplit('.', 1)[-1].lower()}" if filename and "." in filename else ""
                    if ctype in {"application/pdf", "image/png", "image/jpeg"} or ext in _ALLOWED_ATTACHMENT_EXTS:
                        attachments.append(
                            {
                                "filename": filename or f"attachment{ext or '.pdf'}",
                                "mime_type": ctype or "application/pdf",
                                "bytes": payload,
                            }
                        )
            elif ctype == "text/plain" and disp != "attachment":
                try:
                    plain_parts.append(part.get_content())
                except Exception:
                    raw = part.get_payload(decode=True)
                    if raw:
                        plain_parts.append(raw.decode("utf-8", errors="replace"))
    else:
        try:
            plain_parts.append(msg.get_content())
        except Exception:
            raw = msg.get_payload(decode=True)
            if raw:
                plain_parts.append(raw.decode("utf-8", errors="replace"))

    return "\n".join(plain_parts).strip(), attachments


def _synthetic_message_id(sender: str, subject: str, date_hdr: str) -> str:
    digest = hashlib.sha256(f"{sender}|{subject}|{date_hdr}".encode("utf-8")).hexdigest()[:24]
    return f"<synthetic-{digest}@reconcilebot.local>"


def _parse_email_date(date_hdr: str) -> datetime:
    if date_hdr:
        try:
            dt = parsedate_to_datetime(date_hdr)
            if dt.tzinfo is None:
                return dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            pass
    return datetime.now(timezone.utc)


def _route_fetched_emails(db: Session, parsed_emails: list[dict[str, Any]]) -> dict[str, int]:
    """Two-lane routing across fetched emails: CASE_REPLY vs DOCUMENT_HARVEST (dependency-sorted)."""
    case_replies = 0
    ignored_count = 0
    harvest_candidates: list[dict[str, Any]] = []

    for em in parsed_emails:
        msg_id = em["message_id"]
        if db.scalar(select(ProcessedEmail).where(ProcessedEmail.message_id == msg_id)):
            continue

        sender = em["sender"]
        subject = em["subject"]
        body = em["body"]
        in_reply_to = em.get("in_reply_to")
        references = em.get("references")
        attachments = em.get("attachments") or []
        received_at = em["received_at"]
        imap_uid = em.get("imap_uid")

        # Skip loopback messages we originally generated as ReconcileBot outbound emails
        if msg_id.endswith("@reconcilebot.local>") and not in_reply_to:
            db.add(
                ProcessedEmail(
                    message_id=msg_id,
                    imap_uid=imap_uid,
                    sender=sender,
                    subject=subject,
                    received_at=received_at,
                    route_type="IGNORED_NO_ATTACHMENTS",
                    attachment_count=len(attachments),
                    processing_status="PROCESSED",
                )
            )
            db.commit()
            ignored_count += 1
            continue

        # Lane 1 check: Explicit thread reply (`In-Reply-To` / `References` / `[CASE-...]`),
        # OR doc-number match ONLY when it has no PDF attachments (text reply) or explicitly has `Re:` in subject.
        strict_case = resolve_case_for_inbound(
            db,
            subject=subject,
            body=body,
            in_reply_to=in_reply_to,
            references=references,
            allow_doc_number_fallback=(len(attachments) == 0 or subject.lower().lstrip().startswith("re:")),
        )

        if strict_case is not None:
            try:
                res = process_inbound_email(
                    db,
                    from_email=sender,
                    subject=subject,
                    body=body,
                    in_reply_to=in_reply_to,
                    references=references,
                    message_id_header=msg_id,
                    attachments=attachments,
                    case_id_hint=strict_case.id,
                )
                pe = ProcessedEmail(
                    message_id=msg_id,
                    imap_uid=imap_uid,
                    sender=sender,
                    subject=subject,
                    received_at=received_at,
                    route_type="CASE_REPLY",
                    attachment_count=len(attachments),
                    linked_case_numbers_json=[res["case_number"]] if res.get("case_number") else [],
                    harvested_docs_json=[
                        {"document_id": did, "case_number": res.get("case_number"), "intent": res.get("detected_intent")}
                        for did in res.get("ingested_document_ids", [])
                    ],
                    processing_status="PROCESSED",
                )
                db.add(pe)
                db.commit()
                case_replies += 1
            except Exception as exc:
                db.add(
                    ProcessedEmail(
                        message_id=msg_id,
                        imap_uid=imap_uid,
                        sender=sender,
                        subject=subject,
                        received_at=received_at,
                        route_type="CASE_REPLY",
                        attachment_count=len(attachments),
                        processing_status="ERROR",
                        error_message=str(exc),
                    )
                )
                db.commit()
            continue

        # Lane 2: Unmatched email with supported AP attachments -> batch DOCUMENT_HARVEST
        if attachments:
            harvest_candidates.append(em)
        else:
            # Lane 3: Unrelated plain text without case match or attachments
            db.add(
                ProcessedEmail(
                    message_id=msg_id,
                    imap_uid=imap_uid,
                    sender=sender,
                    subject=subject,
                    received_at=received_at,
                    route_type="IGNORED_NO_ATTACHMENTS",
                    attachment_count=0,
                    processing_status="PROCESSED",
                )
            )
            db.commit()
            ignored_count += 1

    harvested_count = 0
    harvested_docs = 0
    if harvest_candidates:
        h_res = harvest_document_emails(db, harvest_candidates, ingestion_channel="EMAIL_AUTO")
        harvested_count = h_res["harvested_email_count"]
        harvested_docs = len(h_res["documents"])

    return {
        "case_replies": case_replies,
        "harvested_emails": harvested_count,
        "harvested_documents": harvested_docs,
        "ignored": ignored_count,
    }


def poll_imap_once(db: Session) -> dict[str, Any]:
    """Poll IMAP INBOX over recent SINCE window (regardless of SEEN/UNSEEN) and deduplicate via ProcessedEmail."""
    if not is_imap_configured():
        return {"ok": False, "imap_configured": False, "case_replies": 0, "harvested_emails": 0, "harvested_documents": 0, "ignored": 0}

    host = settings.imap_host.strip()
    user = settings.imap_user.strip()
    since_str = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%d-%b-%Y")

    fetched_items: list[dict[str, Any]] = []
    with imaplib.IMAP4_SSL(host, int(settings.imap_port)) as client:
        client.login(user, settings.imap_pass)
        client.select("INBOX")
        typ, data = client.search(None, "SINCE", since_str)
        if typ != "OK":
            typ, data = client.search(None, "ALL")
        if typ != "OK" or not data or not data[0]:
            return {"ok": True, "imap_configured": True, "case_replies": 0, "harvested_emails": 0, "harvested_documents": 0, "ignored": 0}

        seq_nums = data[0].split()[-60:]  # Bound window to last 60 recent emails per sweep
        for num in seq_nums:
            ftyp, msg_data = client.fetch(num, "(UID RFC822)")
            if ftyp != "OK" or not msg_data:
                continue

            raw_bytes: bytes | None = None
            imap_uid: str | None = None
            for item in msg_data:
                if isinstance(item, tuple) and len(item) >= 2:
                    meta_bytes, raw_bytes = item[0], item[1]
                    uid_m = _UID_RE.search(meta_bytes or b"")
                    if uid_m:
                        imap_uid = uid_m.group(1).decode("ascii", errors="ignore")
                    break
            if not raw_bytes:
                continue

            parsed = email.message_from_bytes(raw_bytes, policy=email_policy)
            sender = str(parsed.get("From", ""))
            subject = str(parsed.get("Subject", ""))
            date_hdr = str(parsed.get("Date", ""))
            msg_id_hdr = str(parsed.get("Message-ID", "")).strip() or _synthetic_message_id(sender, subject, date_hdr)
            if db.scalar(select(ProcessedEmail).where(ProcessedEmail.message_id == msg_id_hdr)):
                continue

            in_reply_to = str(parsed.get("In-Reply-To", "")).strip() or None
            references = str(parsed.get("References", "")).strip() or None
            body, attachments = _extract_body_and_attachments(parsed)

            fetched_items.append(
                {
                    "message_id": msg_id_hdr,
                    "imap_uid": imap_uid,
                    "sender": sender,
                    "subject": subject,
                    "date_hdr": date_hdr,
                    "received_at": _parse_email_date(date_hdr),
                    "in_reply_to": in_reply_to,
                    "references": references,
                    "body": body,
                    "attachments": attachments,
                }
            )

    summary = _route_fetched_emails(db, fetched_items)
    return {"ok": True, "imap_configured": True, **summary}


async def run_imap_poller_loop(stop_event: asyncio.Event) -> None:
    """Background async IMAP poller active whenever IMAP credentials are configured."""
    while not stop_event.is_set():
        interval = max(5, int(settings.imap_poll_interval_sec or 10))
        try:
            if is_imap_configured():
                with SessionLocal() as db:
                    await asyncio.to_thread(poll_imap_once, db)
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue
