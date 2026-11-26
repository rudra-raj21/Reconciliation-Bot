import base64
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.db.seed import seed_database
from app.db.session import Base, get_db
from app.main import app


@pytest.fixture()
def api_client(tmp_path: Path):
    db_path = tmp_path / "api_phase3.db"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False}, future=True)

    @event.listens_for(engine, "connect")
    def _pragmas(conn, _rec):
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    with TestingSession() as db:
        seed_database(db)

    def _override_db():
        with TestingSession() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def test_full_phase3_demo_batch_dispute_policy_and_treasury(api_client: TestClient):
    # 1. Pitch-safe batch run TWICE -> zero 409 errors
    r1 = api_client.post("/api/v1/demo/run-batch")
    assert r1.status_code == 200
    r2 = api_client.post("/api/v1/demo/run-batch")
    assert r2.status_code == 200
    data = r2.json()
    assert data["scenarios"]["scenario_1"][0]["status"] == "AUTO_APPROVED"
    assert data["scenarios"]["scenario_2"][0]["status"] == "AUTO_APPROVED"
    assert data["scenarios"]["scenario_3"][0]["status"] == "DISPUTED"
    assert data["scenarios"]["scenario_4"][0]["status"] == "QUARANTINED"
    assert data["scenarios"]["scenario_5"][0]["status"] == "QUARANTINED"

    sc3_id = data["scenarios"]["scenario_3"][0]["case_id"]
    sc5_id = data["scenarios"]["scenario_5"][0]["case_id"]

    # 2. Split-screen inspector payload check
    detail3 = api_client.get(f"/api/v1/cases/{sc3_id}")
    assert detail3.status_code == 200
    d3_json = detail3.json()
    assert len(d3_json["documents"]["PO"]) == 1
    assert len(d3_json["documents"]["GRN"]) == 1
    assert len(d3_json["documents"]["INVOICE"]) == 1
    assert len(d3_json["po_ledger"]) == 1

    # 3. Simulate Vendor Credit Note PDF reply for Scenario 3 -> RESOLVED -> AUTO_APPROVED
    cn_resp = api_client.post(f"/api/v1/comms/cases/{sc3_id}/simulate-vendor-reply")
    assert cn_resp.status_code == 200
    cn_data = cn_resp.json()
    assert cn_data["status"] == "AUTO_APPROVED"
    assert cn_data["net_payable_amount"] == "10584.0000"

    # Verify generated Credit Note PDF is persisted and streamable
    cn_file = api_client.get(f"/api/v1/documents/{cn_data['credit_note_document_id']}/file")
    assert cn_file.status_code == 200
    assert cn_file.content.startswith(b"%PDF")

    # 4. NL Policy compile -> save -> re-evaluate Scenario 5 -> AUTO_APPROVED
    comp = api_client.post(
        "/api/v1/policies/compile",
        json={"natural_language_rule": "Auto-approve freight surcharges under $50 for Tier-1 vendors"},
    )
    assert comp.status_code == 200
    comp_json = comp.json()
    save_pol = api_client.post("/api/v1/policies", json=comp_json)
    assert save_pol.status_code == 200

    reeval = api_client.post("/api/v1/policies/re-evaluate")
    assert reeval.status_code == 200
    reeval_json = reeval.json()
    assert reeval_json["flipped_count"] == 1
    assert reeval_json["flipped_cases"][0]["case_id"] == sc5_id
    assert "CASE-INV-8841A" in reeval_json["skipped_fraud_cases"]

    # 5. Treasury Discount Optimizer, Vendor Risk, ERP GL, ROI & Audit Pack
    roi = api_client.get("/api/v1/analytics/roi").json()
    assert roi["auto_approved_count"] == 4  # SC1, SC2, SC3 (resolved), SC5 (reevaluated)
    assert roi["touchless_rate_pct"] == 80.0

    disc = api_client.get("/api/v1/treasury/discount-optimizer").json()
    assert len(disc["items"]) >= 2

    vendors = api_client.get("/api/v1/analytics/vendors").json()
    assert any(v["vendor_code"] == "VND-APEX" and v["risk_tier"] == "HIGH" for v in vendors["vendors"])

    gls = api_client.get("/api/v1/erp/gl-entries").json()
    assert len(gls["entries"]) == 4

    audit_pdf = api_client.get(f"/api/v1/cases/{sc3_id}/audit-pack?format=pdf")
    assert audit_pdf.status_code == 200
    assert audit_pdf.content.startswith(b"%PDF")


def test_email_webhook_and_multipart_upload_and_quarantined_credit_note(api_client: TestClient):
    # Reset clean
    assert api_client.post("/api/v1/demo/reset").status_code == 200

    # Test multipart upload using SC1 files
    sc_dir = Path("storage/generated/scenarios")
    files = [
        ("files", ("SC1_PO_2026_101.pdf", (sc_dir / "SC1_PO_2026_101.pdf").read_bytes(), "application/pdf")),
        ("files", ("SC1_GRN_2026_101.jpg", (sc_dir / "SC1_GRN_2026_101.jpg").read_bytes(), "image/jpeg")),
    ]
    up = api_client.post("/api/v1/documents/upload", files=files)
    assert up.status_code == 200

    # Test Email Webhook delivering SC1 Invoice
    inv_b64 = base64.b64encode((sc_dir / "SC1_INV_2026_101.pdf").read_bytes()).decode("ascii")
    wh = api_client.post(
        "/api/v1/ingest/email-webhook",
        json={
            "from_email": "billing@precisionfluidics.com",
            "subject": "Invoice INV-2026-101",
            "attachments": [{"filename": "SC1_INV_2026_101.pdf", "mime_type": "application/pdf", "content_base64": inv_b64}],
        },
    )
    assert wh.status_code == 200
    assert wh.json()["ingested"][0]["cases"][0]["status"] == "AUTO_APPROVED"
