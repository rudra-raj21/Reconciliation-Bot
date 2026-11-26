from decimal import Decimal
from typing import Literal

from pydantic import BaseModel


class SimulateVendorReplyRequest(BaseModel):
    note: str | None = None
    credit_note_number: str | None = None


class EmailWebhookAttachment(BaseModel):
    filename: str
    mime_type: str = "application/pdf"
    content_base64: str


class EmailWebhookRequest(BaseModel):
    from_email: str
    subject: str
    body: str = ""
    in_reply_to: str | None = None
    references: str | None = None
    message_id_header: str | None = None
    attachments: list[EmailWebhookAttachment] = []


class SendCaseMessageRequest(BaseModel):
    message_id: int | None = None
    subject: str | None = None
    body: str | None = None
    recipient_address: str | None = None
    recipient_type: Literal["VENDOR", "WAREHOUSE"] = "VENDOR"
    channel: Literal["EMAIL", "SLACK"] = "EMAIL"


class SimulateInboundReplyRequest(BaseModel):
    sender_type: Literal["VENDOR", "WAREHOUSE"] = "VENDOR"
    body: str
    subject: str | None = None
    from_email: str | None = None


class CommsSettingsUpdateRequest(BaseModel):
    sandbox_recipient_email: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_user: str | None = None
    smtp_pass: str | None = None
    smtp_from: str | None = None
    imap_host: str | None = None
    imap_port: int | None = None
    imap_user: str | None = None
    imap_pass: str | None = None
    imap_poll_interval_sec: int | None = None
    slack_webhook_url: str | None = None
    auto_send_dispute_threshold_dec: Decimal | None = None
    app_public_url: str | None = None


class TestEmailRequest(BaseModel):
    to_email: str | None = None


class WarehouseLineSubmission(BaseModel):
    line_id: int | None = None
    sku: str | None = None
    description: str | None = None
    received_qty: Decimal | None = None
    accepted_qty: Decimal
    rejected_qty: Decimal = Decimal("0")
    rejection_reason: str | None = None
    uom: str | None = None


class WarehouseMagicSubmitRequest(BaseModel):
    inspector_name: str = "Receiving Inspector"
    notes: str | None = None
    lines: list[WarehouseLineSubmission]
