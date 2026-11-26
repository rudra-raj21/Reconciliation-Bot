import base64
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.models import InboxMessage, ReconciliationCase, WarehouseMagicLink
from app.db.seed import seed_database
from app.db.session import Base, ensure_sqlite_schema_compatible, get_db
from app.main import app
from app.services.dispute_service import simulate_vendor_credit_note_reply
from app.services.idp_extractor import register_mock_fixture
from app.services.ingestion import compute_sha256
from synthetic_gen.generator import _build_extracted_payload
from synthetic_gen.pdf_templates import render_commercial_pdf


@pytest.fixture()
def comms_client(tmp_path: Path):
    db_path = tmp_path / "comms_omni.db"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False}, future=True)

    @event.listens_for(engine, "connect")
    def _pragmas(conn, _rec):
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    Base.metadata.create_all(engine)
    ensure_sqlite_schema_compatible(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    with TestingSession() as db:
        seed_database(db)

    def _override_db():
        with TestingSession() as session:
            yield session

    orig_sandbox = settings.sandbox_recipient_email
    orig_slack = settings.slack_webhook_url
    orig_smtp_host = settings.smtp_host
    orig_smtp_port = settings.smtp_port
    orig_smtp_user = settings.smtp_user
    orig_smtp_pass = settings.smtp_pass
    orig_smtp_from = settings.smtp_from
    orig_imap_host = settings.imap_host
    orig_imap_port = settings.imap_port
    orig_imap_user = settings.imap_user
    orig_imap_pass = settings.imap_pass
    orig_threshold = settings.auto_send_dispute_threshold_dec

    app.dependency_overrides[get_db] = _override_db
    try:
        with TestClient(app) as client:
            yield client, TestingSession, tmp_path
    finally:
        app.dependency_overrides.clear()
        settings.sandbox_recipient_email = orig_sandbox
        settings.slack_webhook_url = orig_slack
        settings.smtp_host = orig_smtp_host
        settings.smtp_port = orig_smtp_port
        settings.smtp_user = orig_smtp_user
        settings.smtp_pass = orig_smtp_pass
        settings.smtp_from = orig_smtp_from
        settings.imap_host = orig_imap_host
        settings.imap_port = orig_imap_port
        settings.imap_user = orig_imap_user
        settings.imap_pass = orig_imap_pass
        settings.auto_send_dispute_threshold_dec = orig_threshold


def _make_doc_bytes(tmp_path: Path, spec: dict) -> tuple[bytes, str]:
    pdf_path = tmp_path / f"{spec['doc_number']}.pdf"
    bboxes = render_commercial_pdf(pdf_path, spec)
    raw = pdf_path.read_bytes()
    sha = compute_sha256(raw)
    register_mock_fixture(sha, _build_extracted_payload(spec, bboxes))
    return raw, pdf_path.name


def test_tiered_approval_guardrail_and_draft_dispatch(comms_client):
    client, SessionCls, tmp_path = comms_client

    # 1. Variance > $500 (Scenario 3: $1,512 overbill) -> PENDING_APPROVAL draft
    r_sc3 = client.post("/api/v1/demo/run/3")
    assert r_sc3.status_code == 200
    sc3_id = r_sc3.json()["cases"][0]["case_id"]

    threads_resp = client.get("/api/v1/comms/threads").json()
    sc3_thread = next(t for t in threads_resp["threads"] if t["case_id"] == sc3_id)
    assert sc3_thread["has_pending_draft"] is True
    assert sc3_thread["sla_status"] == "DRAFT_APPROVAL_NEEDED"
    draft_msg = sc3_thread["messages"][0]
    assert draft_msg["approval_status"] == "PENDING_APPROVAL"
    assert draft_msg["status"] == "DRAFT"

    # Approve & Send Draft
    send_resp = client.post(
        f"/api/v1/comms/cases/{sc3_id}/send",
        json={
            "message_id": draft_msg["id"],
            "subject": draft_msg["subject"],
            "body": draft_msg["body"] + "\n\nReviewed by AP Controller.",
        },
    )
    assert send_resp.status_code == 200
    sent_msg = send_resp.json()["message"]
    assert sent_msg["approval_status"] == "APPROVED_SENT"
    assert sent_msg["status"] == "SENT"
    assert sent_msg["sla_due_at"] is not None

    # 2. Variance <= $500 ($200 overbill) -> AUTO_SENT immediately
    po_bytes, po_name = _make_doc_bytes(
        tmp_path,
        {
            "doc_type": "PO",
            "doc_number": "PO-SMALL-200",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "issue_date": "2026-11-01",
            "payment_terms": "Net 30",
            "subtotal": "1000.00",
            "tax_amount": "0.00",
            "grand_total": "1000.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-SM-1",
                    "description": "Precision Seal",
                    "quantity": "10",
                    "uom": "UNIT",
                    "unit_price": "100.00",
                    "line_total": "1000.00",
                }
            ],
        },
    )
    grn_bytes, grn_name = _make_doc_bytes(
        tmp_path,
        {
            "doc_type": "GRN",
            "doc_number": "GRN-SMALL-200",
            "po_number": "PO-SMALL-200",
            "vendor_name": "Precision Fluidics Corp.",
            "issue_date": "2026-11-02",
            "subtotal": "800.00",
            "tax_amount": "0.00",
            "grand_total": "800.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-SM-1",
                    "description": "Precision Seal",
                    "quantity": "8",
                    "accepted_quantity": "8",
                    "rejected_quantity": "0",
                    "uom": "UNIT",
                    "unit_price": "100.00",
                    "line_total": "800.00",
                }
            ],
        },
    )
    inv_bytes, inv_name = _make_doc_bytes(
        tmp_path,
        {
            "doc_type": "INVOICE",
            "doc_number": "INV-SMALL-200",
            "po_number": "PO-SMALL-200",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "vendor_bank_account": "US42-PREF-7721-0018",
            "issue_date": "2026-11-03",
            "payment_terms": "Net 30",
            "subtotal": "1000.00",
            "tax_amount": "0.00",
            "grand_total": "1000.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-SM-1",
                    "description": "Precision Seal",
                    "quantity": "10",
                    "uom": "UNIT",
                    "unit_price": "100.00",
                    "line_total": "1000.00",
                }
            ],
        },
    )
    up = client.post(
        "/api/v1/documents/upload",
        files=[
            ("files", (po_name, po_bytes, "application/pdf")),
            ("files", (grn_name, grn_bytes, "application/pdf")),
            ("files", (inv_name, inv_bytes, "application/pdf")),
        ],
    )
    assert up.status_code == 200
    small_case_id = up.json()["uploaded"][-1]["cases"][0]["id"]

    msgs = client.get(f"/api/v1/comms/messages?case_id={small_case_id}").json()["messages"]
    assert len(msgs) == 1
    assert msgs[0]["approval_status"] == "AUTO_SENT"
    assert msgs[0]["status"] == "SENT"


def test_sandbox_override_and_mock_smtp_delivery(comms_client):
    client, _SessionCls, _tmp_path = comms_client
    sc3_id = client.post("/api/v1/demo/run/3").json()["cases"][0]["case_id"]

    upd = client.post(
        "/api/v1/comms/settings",
        json={"sandbox_recipient_email": "judge@hackathon.dev"},
    )
    assert upd.status_code == 200
    assert upd.json()["sandbox_active"] is True

    settings.smtp_host = "smtp.example.com"
    settings.smtp_user = "ap-bot@example.com"
    settings.smtp_pass = "secret"

    mock_smtp_inst = MagicMock()
    with patch("app.services.email_transport.smtplib.SMTP", return_value=mock_smtp_inst) as mock_smtp_cls:
        mock_smtp_inst.__enter__.return_value = mock_smtp_inst
        resp = client.post(
            f"/api/v1/comms/cases/{sc3_id}/send",
            json={"body": "Please confirm receipt of Credit Note request."},
        )
        assert resp.status_code == 200
        mock_smtp_cls.assert_called_once()
        mock_smtp_inst.send_message.assert_called_once()
        sent_email_obj = mock_smtp_inst.send_message.call_args[0][0]
        assert sent_email_obj["To"] == "judge@hackathon.dev"
        assert "[SANDBOX ->" in sent_email_obj["Subject"]
        assert "[CASE-" in sent_email_obj["Subject"]

    msg_data = resp.json()["message"]
    assert msg_data["delivery_mode"] == "SANDBOX_REDIRECT"
    assert msg_data["recipient_address"] == "judge@hackathon.dev"
    assert msg_data["subject"].startswith("[SANDBOX ->")


def test_inbound_intent_classification_and_webhook_credit_note_resolution(comms_client):
    client, SessionCls, tmp_path = comms_client

    # Run SC3 and SC4
    r_batch = client.post("/api/v1/demo/run-batch").json()
    sc3_id = r_batch["scenarios"]["scenario_3"][0]["case_id"]
    sc3_num = r_batch["scenarios"]["scenario_3"][0]["case_number"]
    sc4_id = r_batch["scenarios"]["scenario_4"][0]["case_id"]

    # 1. Plain-text reply promising a Credit Note
    r_promise = client.post(
        f"/api/v1/comms/cases/{sc3_id}/simulate-inbound-reply",
        json={
            "sender_type": "VENDOR",
            "body": "We apologize for the short shipment and will issue a Credit Note for $1,512.00 by Friday.",
        },
    )
    assert r_promise.status_code == 200
    assert r_promise.json()["detected_intent"] == "CREDIT_NOTE_PROMISED"

    # 2. Inbound email webhook with [CASE-...] + attached Credit Note PDF auto-reconciles & resolves SC3
    cn_spec = {
        "doc_type": "CREDIT_NOTE",
        "doc_number": "CN-WEBHOOK-303",
        "po_number": "PO-2026-303",
        "reference_invoice": "INV-2026-303",
        "vendor_name": "Apex Industrial Supply Co.",
        "vendor_tax_id": "94-3829104",
        "issue_date": "2026-11-23",
        "subtotal": "4200.00",
        "tax_amount": "336.00",
        "surcharge_total": "0.00",
        "grand_total": "4536.00",
        "line_items": [
            {
                "line_id": "CN-1",
                "sku": "SKU-AX-900",
                "description": "Credit: Servo Actuator Module XR-9",
                "quantity": "30",
                "uom": "UNIT",
                "unit_price": "140.00",
                "line_total": "4200.00",
            }
        ],
    }
    cn_bytes, cn_name = _make_doc_bytes(tmp_path, cn_spec)
    cn_b64 = base64.b64encode(cn_bytes).decode("ascii")

    wh = client.post(
        "/api/v1/comms/webhooks/inbound-email",
        json={
            "from_email": "billing@titanflowhyd.com",
            "subject": f"Re: [{sc3_num}] Attached Credit Note {cn_spec['doc_number']}",
            "body": "Please see attached Credit Note resolving the 10 rejected valves.",
            "message_id_header": "<cn-reply-300@titanflow.example>",
            "attachments": [
                {
                    "filename": cn_name,
                    "mime_type": "application/pdf",
                    "content_base64": cn_b64,
                }
            ],
        },
    )
    assert wh.status_code == 200
    wh_data = wh.json()
    assert wh_data["case_status"] == "AUTO_APPROVED"
    assert wh_data["net_payable_amount"] == "10584.0000"

    # 3. Dispute Rejection reply adds VENDOR_DISPUTED_CLAIM & escalates
    r_sc3_again = client.post("/api/v1/demo/run/3").json()
    sc3b_id = r_sc3_again["cases"][0]["case_id"]
    r_reject = client.post(
        f"/api/v1/comms/cases/{sc3b_id}/simulate-inbound-reply",
        json={
            "sender_type": "VENDOR",
            "body": "We disagree with your claim. The charges are valid and stand as billed; we refuse credit.",
        },
    )
    assert r_reject.status_code == 200
    assert r_reject.json()["detected_intent"] == "DISPUTE_REJECTED"
    assert r_reject.json()["case_status"] == "QUARANTINED"

    detail_rejected = client.get(f"/api/v1/cases/{sc3b_id}").json()
    assert any(d["code"] == "VENDOR_DISPUTED_CLAIM" for d in detail_rejected["discrepancies"])

    # 4. Bank change explanation on SC4 must never clear BEC_BANK_MISMATCH fraud hold
    r_bank = client.post(
        f"/api/v1/comms/cases/{sc4_id}/simulate-inbound-reply",
        json={
            "sender_type": "VENDOR",
            "body": "Our routing number and beneficiary bank account changed last week for wire instructions.",
        },
    )
    assert r_bank.status_code == 200
    assert r_bank.json()["detected_intent"] == "BANK_CHANGE_EXPLANATION"
    assert r_bank.json()["case_status"] == "QUARANTINED"


def test_warehouse_magic_link_portal_and_sla_escalation(comms_client):
    client, SessionCls, tmp_path = comms_client

    # Upload PO + Invoice without GRN -> triggers MISSING_GRN + WarehouseMagicLink + Slack notification
    po_bytes, po_name = _make_doc_bytes(
        tmp_path,
        {
            "doc_type": "PO",
            "doc_number": "PO-WH-900",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "issue_date": "2026-11-05",
            "payment_terms": "2/10 Net 30",
            "subtotal": "2000.00",
            "tax_amount": "0.00",
            "grand_total": "2000.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-WH-900",
                    "description": "High-Pressure Manifold",
                    "quantity": "20",
                    "uom": "UNIT",
                    "unit_price": "100.00",
                    "line_total": "2000.00",
                }
            ],
        },
    )
    inv_bytes, inv_name = _make_doc_bytes(
        tmp_path,
        {
            "doc_type": "INVOICE",
            "doc_number": "INV-WH-900",
            "po_number": "PO-WH-900",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "vendor_bank_account": "US42-PREF-7721-0018",
            "issue_date": "2026-11-06",
            "payment_terms": "2/10 Net 30",
            "subtotal": "2000.00",
            "tax_amount": "0.00",
            "grand_total": "2000.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-WH-900",
                    "description": "High-Pressure Manifold",
                    "quantity": "20",
                    "uom": "UNIT",
                    "unit_price": "100.00",
                    "line_total": "2000.00",
                }
            ],
        },
    )

    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None
    settings.slack_webhook_url = "https://hooks.slack.com/services/TEST/WEBHOOK/URL"

    with patch("app.services.warehouse_portal.httpx.post", return_value=mock_resp) as mock_slack:
        up = client.post(
            "/api/v1/documents/upload",
            files=[
                ("files", (po_name, po_bytes, "application/pdf")),
                ("files", (inv_name, inv_bytes, "application/pdf")),
            ],
        )
        assert up.status_code == 200
        mock_slack.assert_called_once()

    wh_case_id = up.json()["uploaded"][-1]["cases"][0]["id"]
    assert up.json()["uploaded"][-1]["cases"][0]["status"] == "INVESTIGATING"

    with SessionCls() as db:
        link = db.scalar(select(WarehouseMagicLink).where(WarehouseMagicLink.case_id == wh_case_id))
        assert link is not None
        token = link.token
        # Force SLA overdue to test run-sla-check
        wh_msg = db.scalar(
            select(InboxMessage).where(
                InboxMessage.case_id == wh_case_id,
                InboxMessage.direction == "OUTBOUND",
            )
        )
        assert wh_msg is not None
        assert wh_msg.delivery_mode == "LIVE_SLACK"
        wh_msg.sla_due_at = datetime.now(timezone.utc) - timedelta(hours=2)
        db.commit()

    # Trigger SLA escalation before warehouse submits receipt
    sla_resp = client.post("/api/v1/comms/run-sla-check")
    assert sla_resp.status_code == 200
    assert sla_resp.json()["escalated_count"] == 1

    # Inspect public magic link context
    magic_get = client.get(f"/api/v1/warehouse/magic/{token}")
    assert magic_get.status_code == 200
    ctx = magic_get.json()
    assert ctx["po_number"] == "PO-WH-900"
    assert len(ctx["lines"]) == 1

    # Submit dock receipt via portal -> creates GRN & flips case to AUTO_APPROVED
    line_id = ctx["lines"][0]["line_id"]
    magic_post = client.post(
        f"/api/v1/warehouse/magic/{token}",
        json={
            "inspector_name": "Alex Receiving",
            "notes": "All 20 units verified intact at Dock 4",
            "lines": [
                {
                    "line_id": line_id,
                    "sku": "SKU-WH-900",
                    "description": "High-Pressure Manifold",
                    "accepted_qty": 20,
                    "rejected_qty": 0,
                    "uom": "UNIT",
                }
            ],
        },
    )
    assert magic_post.status_code == 200
    submitted = magic_post.json()
    assert submitted["status"] == "AUTO_APPROVED"
    assert submitted["grn_number"].startswith("GRN-WH-PO-WH-900")
    assert submitted["net_payable_amount"] == "2000.0000"


def test_quarantined_automated_emails_guardrails_policy_demotion_and_credit_note_resolution(comms_client):
    client, _SessionCls, tmp_path = comms_client

    # Enable Judge Sandbox redirect so auto-sent QUARANTINED emails prove sandbox routing
    client.post("/api/v1/comms/settings", json={"sandbox_recipient_email": "judge@quarantine.dev"})

    # 1. Non-fraud QUARANTINED case with unplanned $38.00 freight surcharge (<= $500) -> AUTO_SENT via Sandbox
    po_38, po_38_n = _make_doc_bytes(
        tmp_path,
        {
            "doc_type": "PO",
            "doc_number": "PO-Q-38",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "issue_date": "2026-11-10",
            "payment_terms": "Net 30",
            "subtotal": "500.00",
            "tax_amount": "0.00",
            "grand_total": "500.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "PF-38",
                    "description": "Precision Nozzle Kit",
                    "quantity": "5",
                    "uom": "UNIT",
                    "unit_price": "100.00",
                    "line_total": "500.00",
                }
            ],
        },
    )
    grn_38, grn_38_n = _make_doc_bytes(
        tmp_path,
        {
            "doc_type": "GRN",
            "doc_number": "GRN-Q-38",
            "po_number": "PO-Q-38",
            "vendor_name": "Precision Fluidics Corp.",
            "issue_date": "2026-11-11",
            "subtotal": "500.00",
            "tax_amount": "0.00",
            "grand_total": "500.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "PF-38",
                    "description": "Precision Nozzle Kit",
                    "quantity": "5",
                    "accepted_quantity": "5",
                    "rejected_quantity": "0",
                    "uom": "UNIT",
                    "unit_price": "100.00",
                    "line_total": "500.00",
                }
            ],
        },
    )
    inv_38, inv_38_n = _make_doc_bytes(
        tmp_path,
        {
            "doc_type": "INVOICE",
            "doc_number": "INV-Q-38",
            "po_number": "PO-Q-38",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "vendor_bank_account": "US42-PREF-7721-0018",
            "issue_date": "2026-11-12",
            "payment_terms": "Net 30",
            "subtotal": "500.00",
            "tax_amount": "0.00",
            "surcharge_total": "38.00",
            "grand_total": "538.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "PF-38",
                    "description": "Precision Nozzle Kit",
                    "quantity": "5",
                    "uom": "UNIT",
                    "unit_price": "100.00",
                    "line_total": "500.00",
                }
            ],
            "surcharges": [
                {"category": "FREIGHT", "description": "Express Freight Charge", "amount": "38.00"}
            ],
        },
    )
    up_38 = client.post(
        "/api/v1/documents/upload",
        files=[
            ("files", (po_38_n, po_38, "application/pdf")),
            ("files", (grn_38_n, grn_38, "application/pdf")),
            ("files", (inv_38_n, inv_38, "application/pdf")),
        ],
    )
    assert up_38.status_code == 200
    q38_id = up_38.json()["uploaded"][-1]["cases"][0]["id"]
    assert up_38.json()["uploaded"][-1]["cases"][0]["status"] == "QUARANTINED"

    msgs_38 = client.get(f"/api/v1/comms/messages?case_id={q38_id}").json()["messages"]
    assert len(msgs_38) == 1
    assert msgs_38[0]["approval_status"] == "AUTO_SENT"
    assert msgs_38[0]["delivery_mode"] == "SANDBOX_REDIRECT"
    assert msgs_38[0]["recipient_address"] == "judge@quarantine.dev"
    assert "Placed on Hold" in msgs_38[0]["subject"]

    # Replying with Credit Note PDF on QUARANTINED $38 surcharge resolves it to AUTO_APPROVED
    res_38 = client.post(f"/api/v1/comms/cases/{q38_id}/simulate-vendor-reply")
    assert res_38.status_code == 200
    assert res_38.json()["status"] == "AUTO_APPROVED"
    assert res_38.json()["net_payable_amount"] == "500.0000"

    # 2. BEC_BANK_MISMATCH QUARANTINED case -> ALWAYS PENDING_APPROVAL even if invoice <= $500 ($250)
    po_bec, po_bec_n = _make_doc_bytes(
        tmp_path,
        {
            "doc_type": "PO",
            "doc_number": "PO-BEC-250",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "issue_date": "2026-11-10",
            "subtotal": "250.00",
            "tax_amount": "0.00",
            "grand_total": "250.00",
            "line_items": [
                {"line_id": "L1", "sku": "PF-250", "description": "Micro Valve", "quantity": "5", "uom": "UNIT", "unit_price": "50.00", "line_total": "250.00"}
            ],
        },
    )
    inv_bec, inv_bec_n = _make_doc_bytes(
        tmp_path,
        {
            "doc_type": "INVOICE",
            "doc_number": "INV-BEC-250",
            "po_number": "PO-BEC-250",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "vendor_bank_account": "CAYMAN-9999-FRAUD",
            "issue_date": "2026-11-11",
            "subtotal": "250.00",
            "tax_amount": "0.00",
            "grand_total": "250.00",
            "line_items": [
                {"line_id": "L1", "sku": "PF-250", "description": "Micro Valve", "quantity": "5", "uom": "UNIT", "unit_price": "50.00", "line_total": "250.00"}
            ],
        },
    )
    up_bec = client.post(
        "/api/v1/documents/upload",
        files=[("files", (po_bec_n, po_bec, "application/pdf")), ("files", (inv_bec_n, inv_bec, "application/pdf"))],
    )
    assert up_bec.status_code == 200
    bec_id = up_bec.json()["uploaded"][-1]["cases"][0]["id"]
    bec_num = up_bec.json()["uploaded"][-1]["cases"][0]["case_number"]
    assert up_bec.json()["uploaded"][-1]["cases"][0]["status"] == "QUARANTINED"

    msgs_bec = client.get(f"/api/v1/comms/messages?case_id={bec_id}").json()["messages"]
    assert len(msgs_bec) == 1
    assert msgs_bec[0]["approval_status"] == "PENDING_APPROVAL"
    assert "Bank Account Verification Required" in msgs_bec[0]["subject"]

    # Sending a Credit Note PDF on BEC_BANK_MISMATCH via webhook must NOT clear BEC hold
    cn_bec, cn_bec_n = _make_doc_bytes(
        tmp_path,
        {
            "doc_type": "CREDIT_NOTE",
            "doc_number": "CN-BEC-250",
            "po_number": "PO-BEC-250",
            "vendor_name": "Precision Fluidics Corp.",
            "issue_date": "2026-11-12",
            "subtotal": "250.00",
            "tax_amount": "0.00",
            "grand_total": "250.00",
            "line_items": [
                {"line_id": "CN1", "sku": "PF-250", "description": "Credit Micro Valve", "quantity": "5", "uom": "UNIT", "unit_price": "50.00", "line_total": "250.00"}
            ],
        },
    )
    wh_bec = client.post(
        "/api/v1/comms/webhooks/inbound-email",
        json={
            "from_email": "attacker@fake.test",
            "subject": f"Re: [{bec_num}] Credit Note attached",
            "body": "Please see credit note and release payment.",
            "attachments": [
                {"filename": cn_bec_n, "mime_type": "application/pdf", "content_base64": base64.b64encode(cn_bec).decode("ascii")}
            ],
        },
    )
    assert wh_bec.status_code == 200
    assert wh_bec.json()["case_status"] == "QUARANTINED"
    assert wh_bec.json()["net_payable_amount"] == "0.0000"

    # 3. Demoting an AUTO_APPROVED case > $4,000 via Policy Studio generates outbound quarantine draft in /inbox
    sc1_res = client.post("/api/v1/demo/run/1")
    assert sc1_res.status_code == 200
    sc1_id = sc1_res.json()["cases"][0]["case_id"]
    assert sc1_res.json()["cases"][0]["status"] == "AUTO_APPROVED"
    assert client.get(f"/api/v1/comms/messages?case_id={sc1_id}").json()["messages"] == []

    comp = client.post(
        "/api/v1/policies/compile",
        json={"natural_language_rule": "Quarantine any invoice with a grand total over $2,500 for Tier-1 vendors"},
    ).json()
    client.post("/api/v1/policies", json=comp)
    reeval = client.post("/api/v1/policies/re-evaluate", json={"include_approved": True}).json()
    assert any(c["case_id"] == sc1_id and c["to_state"] == "QUARANTINED" for c in reeval["demoted_to_quarantined"])

    sc1_msgs = client.get(f"/api/v1/comms/messages?case_id={sc1_id}").json()["messages"]
    assert len(sc1_msgs) == 1
    assert sc1_msgs[0]["approval_status"] == "PENDING_APPROVAL"
    assert "Placed on Hold" in sc1_msgs[0]["subject"]
