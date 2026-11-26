import csv
import io
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.seed import seed_database
from app.db.session import Base, ensure_sqlite_schema_compatible, get_db
from app.main import app
from app.services.boardroom_brief import build_boardroom_brief


@pytest.fixture()
def brief_client(tmp_path: Path):
    db_path = tmp_path / "boardroom_brief.db"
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
    orig_smtp_host = settings.smtp_host
    orig_smtp_user = settings.smtp_user
    orig_smtp_pass = settings.smtp_pass

    app.dependency_overrides[get_db] = _override_db
    try:
        with TestClient(app) as client:
            yield client, TestingSession
    finally:
        app.dependency_overrides.clear()
        settings.sandbox_recipient_email = orig_sandbox
        settings.smtp_host = orig_smtp_host
        settings.smtp_user = orig_smtp_user
        settings.smtp_pass = orig_smtp_pass


def test_boardroom_brief_ranking_citations_crops_and_exporters(brief_client):
    client, SessionCls = brief_client

    # Run Scenarios 1-5: produces SC1/SC2 AUTO_APPROVED, SC3 DISPUTED ($4536), SC4 BEC CRITICAL QUARANTINED, SC5 QUARANTINED ($45)
    batch = client.post("/api/v1/demo/run-batch")
    assert batch.status_code == 200

    # 1. Verify internal service builds exact 4 citations + PNG visual crops + Decimal metrics
    with SessionCls() as db:
        brief = build_boardroom_brief(db)
        m = brief["metrics"]
        assert m["total_cases_processed"] == 5
        assert m["total_documents_ingested"] == 13
        assert len(m["run_integrity_sha256"]) == 64

        top3 = brief["top_3_urgent_exceptions"]
        assert len(top3) == 3

        # Urgency ranking: CRITICAL BEC fraud (SC4) or high-dollar DISPUTED (SC3) must precede minor $45 SC5 surcharge hold
        ranks = [item["case_number"] for item in top3]
        assert ranks[0] == "CASE-INV-8841A"  # CRITICAL BEC fraud (weight 10000 + impact)
        assert ranks[1] == "CASE-INV-2026-303"  # HIGH overbill ($4536)
        assert ranks[2] == "CASE-INV-2026-505"  # Minor $45 unplanned surcharge

        for item in top3:
            c = item["citations"]
            assert c["line_or_clause_citation"]
            assert c["metric_proof"]
            assert c["policy_citation"]
            assert c["audit_log_citation"].startswith("AuditEvent #")
            assert f"/cases/{item['case_id']}?discrepancy=" in c["deep_link_url"]
            crop = c["visual_crop_png_bytes"]
            assert isinstance(crop, bytes) and crop.startswith(b"\x89PNG")

    # 2. JSON exporter
    r_json = client.get("/api/v1/reports/boardroom-brief?format=json")
    assert r_json.status_code == 200
    j = r_json.json()
    assert len(j["top_3_urgent_exceptions"]) == 3
    assert "visual_crop_png_bytes" not in j["top_3_urgent_exceptions"][0]["citations"]
    assert j["top_3_urgent_exceptions"][0]["citations"]["visual_crop_data_url"].startswith("data:image/png;base64,")
    assert "# VeriLedger AP Executive Boardroom Brief" in j["markdown"]

    # 3. PDF exporter (%PDF bytes + attachment header)
    r_pdf = client.get("/api/v1/reports/boardroom-brief?format=pdf")
    assert r_pdf.status_code == 200
    assert r_pdf.content.startswith(b"%PDF")
    assert "VeriLedger_Boardroom_Brief_" in r_pdf.headers["content-disposition"]

    # 4. Markdown exporter
    r_md = client.get("/api/v1/reports/boardroom-brief?format=md")
    assert r_md.status_code == 200
    md_text = r_md.text
    assert "## Top 3 Urgent Exceptions" in md_text
    assert "AuditEvent #" in md_text

    # 5. CSV exporter (parseable with exact 19 columns)
    r_csv = client.get("/api/v1/reports/boardroom-brief?format=csv")
    assert r_csv.status_code == 200
    rows = list(csv.DictReader(io.StringIO(r_csv.text)))
    assert len(rows) >= 5
    expected_cols = {
        "Urgency_Rank",
        "Case_Number",
        "Status",
        "Vendor_Name",
        "Vendor_Tier",
        "Invoice_Number",
        "PO_Number",
        "GRN_Numbers",
        "Billed_Total",
        "Net_Payable",
        "Quantified_Risk_Impact",
        "Discrepancy_Type",
        "Severity",
        "Line_Or_Clause_Citation",
        "Metric_Proof",
        "Policy_Citation",
        "Audit_Log_Citation",
        "Document_SHA256",
        "Deep_Link",
    }
    assert set(rows[0].keys()) == expected_cols

    # 6. Email brief endpoint with mocked SMTP
    settings.sandbox_recipient_email = "board@demo.org"
    settings.smtp_host = "smtp.gmail.com"
    settings.smtp_user = "ap@demo.org"
    settings.smtp_pass = "app-pass"
    mock_smtp = MagicMock()
    mock_smtp.__enter__.return_value = mock_smtp
    with patch("app.api.routes_analytics.smtplib.SMTP", return_value=mock_smtp):
        em_resp = client.post("/api/v1/reports/boardroom-brief/email", json={})
        assert em_resp.status_code == 200
        assert em_resp.json()["ok"] is True
        assert em_resp.json()["recipient"] == "board@demo.org"
        mock_smtp.send_message.assert_called_once()
