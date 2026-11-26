from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.seed import seed_database
from app.db.session import Base, get_db
from app.main import app
from app.services.local_pdf_extractor import extract_pdf_with_pymupdf
from synthetic_gen.pdf_templates import render_commercial_pdf


@pytest.fixture()
def api_client(tmp_path: Path):
    db_path = tmp_path / "custom_pdf.db"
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


def _make_custom_po_grn_inv(tmp_path: Path):
    po_path = tmp_path / "custom_po_901.pdf"
    grn_path = tmp_path / "custom_grn_901.pdf"
    inv_path = tmp_path / "custom_inv_901.pdf"

    render_commercial_pdf(
        po_path,
        {
            "doc_type": "PO",
            "doc_number": "PO-CUST-901",
            "po_number": "PO-CUST-901",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "vendor_bank_account": "US42-PREF-7721-0018",
            "issue_date": "2026-11-20",
            "due_date": "2026-12-20",
            "payment_terms": "2/10 Net 30",
            "subtotal": "1200.00",
            "tax_amount": "96.00",
            "surcharge_total": "0.00",
            "grand_total": "1296.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-C-901",
                    "description": "Titanium Needle Valve 0.5in",
                    "quantity": "10",
                    "uom": "UNIT",
                    "unit_price": "120.00",
                    "line_total": "1200.00",
                }
            ],
        },
    )

    # Custom GRN rendered as PDF (not in ground_truth_index)
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(grn_path), pagesize=letter)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(40, 740, "GOODS RECEIPT NOTE (GRN)")
    c.setFont("Helvetica", 11)
    c.drawString(40, 710, "GRN Number: GRN-CUST-901")
    c.drawString(40, 692, "PO Ref: PO-CUST-901")
    c.drawString(40, 674, "Vendor: Precision Fluidics Corp.")
    c.drawString(40, 656, "Receipt Date: 2026-11-22")
    c.drawString(40, 620, "ITEM DESCRIPTION           RCVD   ACCEPTED   REJECTED   UOM")
    c.drawString(40, 598, "Titanium Needle Valve 0.5in   10   10   0   UNIT")
    c.showPage()
    c.save()

    render_commercial_pdf(
        inv_path,
        {
            "doc_type": "INVOICE",
            "doc_number": "INV-CUST-901",
            "po_number": "PO-CUST-901",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "vendor_bank_account": "US42-PREF-7721-0018",
            "issue_date": "2026-11-23",
            "due_date": "2026-12-23",
            "payment_terms": "2/10 Net 30",
            "subtotal": "1200.00",
            "tax_amount": "96.00",
            "surcharge_total": "0.00",
            "grand_total": "1296.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-C-901",
                    "description": "Titanium Needle Valve 0.5in",
                    "quantity": "10",
                    "uom": "UNIT",
                    "unit_price": "120.00",
                    "line_total": "1200.00",
                }
            ],
        },
    )
    return po_path, grn_path, inv_path


def test_local_pymupdf_extractor_bboxes_and_fields(tmp_path: Path):
    po_path, grn_path, inv_path = _make_custom_po_grn_inv(tmp_path)

    inv_ext = extract_pdf_with_pymupdf(inv_path.read_bytes(), inv_path.name)
    assert inv_ext.doc_type == "INVOICE"
    assert inv_ext.doc_number == "INV-CUST-901"
    assert inv_ext.po_number == "PO-CUST-901"
    assert inv_ext.vendor_name == "Precision Fluidics Corp."
    assert inv_ext.vendor_bank_account == "US42-PREF-7721-0018"
    assert str(inv_ext.grand_total) == "1296.00"
    assert len(inv_ext.line_items) == 1
    assert inv_ext.line_items[0].bbox is not None
    assert 0.0 <= inv_ext.line_items[0].bbox.ymin < inv_ext.line_items[0].bbox.ymax <= 1.0

    grn_ext = extract_pdf_with_pymupdf(grn_path.read_bytes(), grn_path.name)
    assert grn_ext.doc_type == "GRN"
    assert grn_ext.doc_number == "GRN-CUST-901"
    assert grn_ext.po_number == "PO-CUST-901"
    assert len(grn_ext.line_items) == 1
    assert str(grn_ext.line_items[0].accepted_quantity) == "10"


def test_batch_upload_reverse_order_duplicate_handling_and_ai_mode_toggle(api_client: TestClient, tmp_path: Path):
    po_path, grn_path, inv_path = _make_custom_po_grn_inv(tmp_path)

    # Ensure DEMO_MOCK_AI=true works on custom PDFs not in ground_truth_index.json
    prev_mode = settings.demo_mock_ai
    try:
        r_mode = api_client.post("/api/v1/config/ai-mode", json={"demo_mock_ai": True})
        assert r_mode.status_code == 200
        assert r_mode.json()["demo_mock_ai"] is True

        # Upload in REVERSE dependency order: Invoice, then GRN, then PO
        files = [
            ("files", (inv_path.name, inv_path.read_bytes(), "application/pdf")),
            ("files", (grn_path.name, grn_path.read_bytes(), "application/pdf")),
            ("files", (po_path.name, po_path.read_bytes(), "application/pdf")),
        ]
        up = api_client.post("/api/v1/documents/upload", files=files)
        assert up.status_code == 200
        uploaded = up.json()["uploaded"]
        assert [u["doc_type"] for u in uploaded] == ["PO", "GRN", "INVOICE"]
        assert uploaded[2]["duplicate"] is False
        assert uploaded[2]["cases"][0]["status"] == "AUTO_APPROVED"

        # Re-uploading identical Invoice returns duplicate=True gracefully
        dup_up = api_client.post(
            "/api/v1/documents/upload",
            files=[("files", (inv_path.name, inv_path.read_bytes(), "application/pdf"))],
        )
        assert dup_up.status_code == 200
        dup_item = dup_up.json()["uploaded"][0]
        assert dup_item["duplicate"] is True
        assert dup_item["cases"][0]["status"] == "AUTO_APPROVED"

        # Toggle AI mode via API endpoint
        r_live = api_client.post("/api/v1/config/ai-mode", json={"demo_mock_ai": False})
        assert r_live.status_code == 200
        assert r_live.json()["demo_mock_ai"] is False
    finally:
        settings.demo_mock_ai = prev_mode
