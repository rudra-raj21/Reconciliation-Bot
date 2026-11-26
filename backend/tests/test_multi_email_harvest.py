from email.message import EmailMessage
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.models import Document, ProcessedEmail
from app.db.seed import seed_database
from app.db.session import Base, ensure_sqlite_schema_compatible, get_db
from app.main import app
from app.services.email_harvester import harvest_document_emails
from app.services.idp_extractor import register_mock_fixture
from app.services.imap_poller import poll_imap_once
from app.services.ingestion import compute_sha256
from synthetic_gen.generator import _build_extracted_payload
from synthetic_gen.pdf_templates import render_commercial_pdf


@pytest.fixture()
def multi_email_client(tmp_path: Path):
    db_path = tmp_path / "multi_email.db"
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

    orig_attrs = {
        k: getattr(settings, k)
        for k in (
            "sandbox_recipient_email",
            "smtp_host",
            "smtp_port",
            "smtp_user",
            "smtp_pass",
            "smtp_from",
            "imap_host",
            "imap_port",
            "imap_user",
            "imap_pass",
            "slack_webhook_url",
        )
    }

    app.dependency_overrides[get_db] = _override_db
    try:
        with TestClient(app) as client:
            yield client, TestingSession, tmp_path
    finally:
        app.dependency_overrides.clear()
        for k, v in orig_attrs.items():
            setattr(settings, k, v)


def _render_and_register(tmp_path: Path, spec: dict) -> tuple[bytes, str]:
    pdf_path = tmp_path / f"{spec['doc_number']}.pdf"
    bboxes = render_commercial_pdf(pdf_path, spec)
    raw = pdf_path.read_bytes()
    sha = compute_sha256(raw)
    register_mock_fixture(sha, _build_extracted_payload(spec, bboxes))
    return raw, pdf_path.name


def test_sandbox_reply_to_header_password_masking_and_smtp_error_reporting(multi_email_client):
    client, _SessionCls, _tmp_path = multi_email_client
    sc3_id = client.post("/api/v1/demo/run/3").json()["cases"][0]["case_id"]

    # Configure SMTP, IMAP, and Judge Sandbox via POST /settings
    upd = client.post(
        "/api/v1/comms/settings",
        json={
            "sandbox_recipient_email": "judge@demo.org",
            "smtp_host": "smtp.gmail.com",
            "smtp_port": 587,
            "smtp_user": "bot@gmail.com",
            "smtp_pass": "abcd-efgh-ijkl-mnop",
            "imap_host": "imap.gmail.com",
            "imap_port": 993,
            "imap_user": "replies@gmail.com",
            "imap_pass": "qrst-uvwx-yz12-3456",
        },
    )
    assert upd.status_code == 200
    s_json = upd.json()
    assert s_json["smtp_pass_set"] is True
    assert s_json["imap_pass_set"] is True
    assert "smtp_pass" not in s_json
    assert "imap_pass" not in s_json
    assert s_json["sandbox_active"] is True

    # Blank password on subsequent POST must preserve existing password
    upd2 = client.post("/api/v1/comms/settings", json={"smtp_pass": "", "imap_pass": ""})
    assert upd2.status_code == 200
    assert settings.smtp_pass == "abcd-efgh-ijkl-mnop"

    # Mock successful SMTP delivery -> verify To, Reply-To, and [CASE-...] subject
    mock_smtp = MagicMock()
    mock_smtp.__enter__.return_value = mock_smtp
    with patch("app.services.email_transport.smtplib.SMTP", return_value=mock_smtp):
        send_resp = client.post(
            f"/api/v1/comms/cases/{sc3_id}/send",
            json={"body": "Disputing overbilled units"},
        )
        assert send_resp.status_code == 200
        assert send_resp.json()["delivery_error"] is None
        sent_email = mock_smtp.send_message.call_args[0][0]
        assert sent_email["To"] == "judge@demo.org"
        assert sent_email["Reply-To"] == "replies@gmail.com"
        assert "[SANDBOX ->" in sent_email["Subject"]
        assert "[CASE-" in sent_email["Subject"]

        # Verify POST /comms/test-email succeeds
        test_res = client.post("/api/v1/comms/test-email").json()
        assert test_res["ok"] is True

    # Simulate SMTP auth failure -> never silently swallowed
    mock_smtp.login.side_effect = RuntimeError("535 Username and Password not accepted")
    with patch("app.services.email_transport.smtplib.SMTP", return_value=mock_smtp):
        fail_resp = client.post(
            f"/api/v1/comms/cases/{sc3_id}/send",
            json={"body": "Retry message"},
        )
        assert fail_resp.status_code == 200
        assert "535 Username and Password not accepted" in fail_resp.json()["delivery_error"]
        assert fail_resp.json()["message"]["status"] == "FAILED"


def test_imap_since_deduplication_via_processed_email_even_when_seen(multi_email_client):
    client, SessionCls, tmp_path = multi_email_client
    sc3 = client.post("/api/v1/demo/run/3").json()["cases"][0]
    sc3_num = sc3["case_number"]

    settings.imap_host = "imap.gmail.com"
    settings.imap_user = "replies@gmail.com"
    settings.imap_pass = "app-pass"

    em = EmailMessage()
    em["From"] = "judge@demo.org"
    em["To"] = "replies@gmail.com"
    em["Subject"] = f"Re: [SANDBOX -> Apex Industrial Supply Co.] [{sc3_num}] Credit Note Request"
    em["Message-ID"] = "<judge-seen-reply-001@gmail.com>"
    em["Date"] = "Thu, 26 Nov 2026 10:30:00 +0000"
    em.set_content("Approved — we will issue a Credit Note for $4,536.00 by Friday.")
    raw_rfc822 = em.as_bytes()

    mock_imap = MagicMock()
    mock_imap.__enter__.return_value = mock_imap
    mock_imap.search.return_value = ("OK", [b"1"])
    mock_imap.fetch.return_value = ("OK", [(b"1 (UID 101 RFC822 {400})", raw_rfc822)])

    with patch("app.services.imap_poller.imaplib.IMAP4_SSL", return_value=mock_imap):
        with SessionCls() as db:
            first = poll_imap_once(db)
            assert first["case_replies"] == 1
            # Repeat poll (simulating message still sitting in SINCE window as SEEN) -> deduplicated!
            second = poll_imap_once(db)
            assert second["case_replies"] == 0
            assert second["harvested_emails"] == 0

            pe_rows = db.scalars(select(ProcessedEmail)).all()
            assert len(pe_rows) == 1
            assert pe_rows[0].route_type == "CASE_REPLY"
            assert pe_rows[0].imap_uid == "101"


def test_harvest_three_separate_emails_reverse_order_same_batch(multi_email_client):
    client, SessionCls, tmp_path = multi_email_client

    po_spec = {
        "doc_type": "PO",
        "doc_number": "PO-HARV-701",
        "po_number": "PO-HARV-701",
        "vendor_name": "Precision Fluidics Corp.",
        "vendor_tax_id": "77-1940281",
        "issue_date": "2026-11-10",
        "payment_terms": "2/10 Net 30",
        "subtotal": "1000.00",
        "tax_amount": "80.00",
        "grand_total": "1080.00",
        "line_items": [
            {
                "line_id": "L1",
                "sku": "PF-HARV-1",
                "description": "Precision Rotary Seal",
                "quantity": "10",
                "uom": "UNIT",
                "unit_price": "100.00",
                "line_total": "1000.00",
            }
        ],
    }
    grn_spec = {
        "doc_type": "GRN",
        "doc_number": "GRN-HARV-701",
        "po_number": "PO-HARV-701",
        "vendor_name": "Precision Fluidics Corp.",
        "issue_date": "2026-11-11",
        "subtotal": "1000.00",
        "tax_amount": "0.00",
        "grand_total": "1000.00",
        "line_items": [
            {
                "line_id": "L1",
                "sku": "PF-HARV-1",
                "description": "Precision Rotary Seal",
                "quantity": "10",
                "accepted_quantity": "10",
                "rejected_quantity": "0",
                "uom": "UNIT",
                "unit_price": "100.00",
                "line_total": "1000.00",
            }
        ],
    }
    inv_spec = {
        "doc_type": "INVOICE",
        "doc_number": "INV-HARV-701",
        "po_number": "PO-HARV-701",
        "vendor_name": "Precision Fluidics Corp.",
        "vendor_tax_id": "77-1940281",
        "vendor_bank_account": "US42-PREF-7721-0018",
        "issue_date": "2026-11-12",
        "payment_terms": "2/10 Net 30",
        "subtotal": "1000.00",
        "tax_amount": "80.00",
        "grand_total": "1080.00",
        "line_items": [
            {
                "line_id": "L1",
                "sku": "PF-HARV-1",
                "description": "Precision Rotary Seal",
                "quantity": "10",
                "uom": "UNIT",
                "unit_price": "100.00",
                "line_total": "1000.00",
            }
        ],
    }

    inv_b, inv_n = _render_and_register(tmp_path, inv_spec)
    grn_b, grn_n = _render_and_register(tmp_path, grn_spec)
    po_b, po_n = _render_and_register(tmp_path, po_spec)

    # Reverse arrival order across 3 completely separate emails
    emails = [
        {
            "message_id": "<email-a-inv@supplier.example>",
            "sender": "billing@precisionfluidics.com",
            "subject": "Invoice INV-HARV-701",
            "attachments": [{"filename": inv_n, "mime_type": "application/pdf", "bytes": inv_b}],
        },
        {
            "message_id": "<email-b-grn@warehouse.example>",
            "sender": "dock@warehouse.local",
            "subject": "Delivery Receipt GRN-HARV-701",
            "attachments": [{"filename": grn_n, "mime_type": "application/pdf", "bytes": grn_b}],
        },
        {
            "message_id": "<email-c-po@procurement.example>",
            "sender": "buyer@company.com",
            "subject": "Purchase Order PO-HARV-701",
            "attachments": [{"filename": po_n, "mime_type": "application/pdf", "bytes": po_b}],
        },
    ]

    with SessionCls() as db:
        res = harvest_document_emails(db, emails, ingestion_channel="EMAIL_AUTO")
        assert res["harvested_email_count"] == 3
        assert len(res["cases"]) == 1
        assert res["cases"][0]["status"] == "AUTO_APPROVED"
        assert res["cases"][0]["net_payable_amount"] == "1080.0000"

        docs = db.scalars(select(Document).where(Document.ingestion_channel == "EMAIL_AUTO")).all()
        assert len(docs) == 3

    # Also verify simulate-multi-email-batch and harvested-emails feed endpoints
    sim_resp = client.post("/api/v1/comms/simulate-multi-email-batch")
    assert sim_resp.status_code == 200
    assert sim_resp.json()["cases"][0]["status"] == "AUTO_APPROVED"

    feed = client.get("/api/v1/comms/harvested-emails").json()["harvested_emails"]
    assert len(feed) >= 6


def test_three_separate_poll_cycles_out_of_order_retro_link(multi_email_client):
    client, SessionCls, tmp_path = multi_email_client

    po_spec = {
        "doc_type": "PO",
        "doc_number": "PO-POLL-802",
        "po_number": "PO-POLL-802",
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
                "sku": "PF-POLL-1",
                "description": "Check Valve Pack",
                "quantity": "5",
                "uom": "UNIT",
                "unit_price": "100.00",
                "line_total": "500.00",
            }
        ],
    }
    grn_spec = {
        "doc_type": "GRN",
        "doc_number": "GRN-POLL-802",
        "po_number": "PO-POLL-802",
        "vendor_name": "Precision Fluidics Corp.",
        "issue_date": "2026-11-11",
        "subtotal": "500.00",
        "tax_amount": "0.00",
        "grand_total": "500.00",
        "line_items": [
            {
                "line_id": "L1",
                "sku": "PF-POLL-1",
                "description": "Check Valve Pack",
                "quantity": "5",
                "accepted_quantity": "5",
                "rejected_quantity": "0",
                "uom": "UNIT",
                "unit_price": "100.00",
                "line_total": "500.00",
            }
        ],
    }
    inv_spec = {
        "doc_type": "INVOICE",
        "doc_number": "INV-POLL-802",
        "po_number": "PO-POLL-802",
        "vendor_name": "Precision Fluidics Corp.",
        "vendor_tax_id": "77-1940281",
        "vendor_bank_account": "US42-PREF-7721-0018",
        "issue_date": "2026-11-12",
        "payment_terms": "Net 30",
        "subtotal": "500.00",
        "tax_amount": "0.00",
        "grand_total": "500.00",
        "line_items": [
            {
                "line_id": "L1",
                "sku": "PF-POLL-1",
                "description": "Check Valve Pack",
                "quantity": "5",
                "uom": "UNIT",
                "unit_price": "100.00",
                "line_total": "500.00",
            }
        ],
    }

    inv_b, inv_n = _render_and_register(tmp_path, inv_spec)
    po_b, po_n = _render_and_register(tmp_path, po_spec)
    grn_b, grn_n = _render_and_register(tmp_path, grn_spec)

    with SessionCls() as db:
        # Cycle 1: Invoice arrives alone -> INVESTIGATING (MISSING_PO)
        r1 = harvest_document_emails(
            db,
            [{
                "message_id": "<poll-cycle-1-inv@vendor.test>",
                "sender": "ar@precisionfluidics.com",
                "subject": "INV-POLL-802",
                "attachments": [{"filename": inv_n, "mime_type": "application/pdf", "bytes": inv_b}],
            }],
        )
        case_id = r1["cases"][0]["id"]
        assert r1["cases"][0]["status"] == "INVESTIGATING"
        d1 = client.get(f"/api/v1/cases/{case_id}").json()
        assert d1["discrepancies"][0]["code"] == "MISSING_PO"

        # Cycle 2: PO arrives -> retro-links -> INVESTIGATING (MISSING_GRN)
        r2 = harvest_document_emails(
            db,
            [{
                "message_id": "<poll-cycle-2-po@proc.test>",
                "sender": "buyer@company.com",
                "subject": "PO-POLL-802",
                "attachments": [{"filename": po_n, "mime_type": "application/pdf", "bytes": po_b}],
            }],
        )
        assert r2["cases"][0]["status"] == "INVESTIGATING"
        d2 = client.get(f"/api/v1/cases/{case_id}").json()
        assert d2["discrepancies"][0]["code"] == "MISSING_GRN"

        # Cycle 3: GRN arrives -> retro-links -> AUTO_APPROVED
        r3 = harvest_document_emails(
            db,
            [{
                "message_id": "<poll-cycle-3-grn@dock.test>",
                "sender": "dock@company.com",
                "subject": "GRN-POLL-802",
                "attachments": [{"filename": grn_n, "mime_type": "application/pdf", "bytes": grn_b}],
            }],
        )
        assert r3["cases"][0]["id"] == case_id
        assert r3["cases"][0]["status"] == "AUTO_APPROVED"
        d3 = client.get(f"/api/v1/cases/{case_id}").json()
        assert d3["status"] == "AUTO_APPROVED"
        assert len(d3["documents"]["PO"]) == 1
        assert len(d3["documents"]["GRN"]) == 1
        assert len(d3["documents"]["INVOICE"]) == 1
