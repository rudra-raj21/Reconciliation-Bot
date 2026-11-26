from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.seed import seed_database
from app.db.session import Base, get_db
from app.main import app


@pytest.fixture()
def api_client(tmp_path: Path):
    db_path = tmp_path / "custom_import.db"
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


def _build_grid_pdf(path: Path, header_lines: list[str], table_rows: list[list[str]], footer_lines: list[str]) -> None:
    styles = getSampleStyleSheet()
    story = [Paragraph(f"<b>{header_lines[0]}</b>", styles["Title"])]
    for h in header_lines[1:]:
        story.append(Paragraph(h, styles["Normal"]))
    story.append(Spacer(1, 14))

    t = Table(table_rows)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.75, colors.grey),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    story.append(t)
    story.append(Spacer(1, 14))
    for f in footer_lines:
        story.append(Paragraph(f, styles["Normal"]))
    SimpleDocTemplate(str(path), pagesize=letter).build(story)


def _generate_custom_trio(tmp_path: Path, suffix: str = "1001"):
    po_path = tmp_path / f"custom_po_{suffix}.pdf"
    grn_path = tmp_path / f"custom_grn_{suffix}.pdf"
    inv_path = tmp_path / f"custom_inv_{suffix}.pdf"

    _build_grid_pdf(
        po_path,
        [
            "PURCHASE ORDER",
            f"PO Number: PO-2026-{suffix}",
            "Vendor: Precision Fluidics Corp.",
            "Tax ID: 77-1940281",
            "Bank Account: US42-PREF-7721-0018",
            "Issue Date: 2026-11-18",
            "Payment Terms: 2/10 Net 30",
        ],
        [
            ["SKU", "Description", "Qty", "UOM", "Unit Price", "Line Total"],
            ["SKU-PF-1001", "Cryogenic Check\nValve 2in", "15", "UNIT", "$200.00", "$3,000.00"],
        ],
        [
            "Subtotal: $3,000.00",
            "Tax (8%): $240.00",
            "Grand Total: $3,240.00",
        ],
    )

    _build_grid_pdf(
        grn_path,
        [
            "GOODS RECEIPT NOTE",
            f"GRN Number: GRN-2026-{suffix}",
            f"PO Ref: PO #2026-{suffix}",
            "Vendor: Precision Fluidics Corp.",
            "Receipt Date: 2026-11-20",
        ],
        [
            ["SKU", "Item Description", "Received Qty", "Accepted Qty", "Rejected Qty", "UOM"],
            ["SKU-PF-1001", "Cryogenic Check\nValve 2in", "15", "15", "0", "UNIT"],
        ],
        ["Dock Note: Received in full with zero damage."],
    )

    _build_grid_pdf(
        inv_path,
        [
            "TAX INVOICE",
            "Invoice Number: INV-PF-9012",
            f"Order No: 2026-{suffix}",
            "Bill To: Acme Manufacturing Corp.",
            "Vendor: Precision Fluidics Corp.",
            "Tax ID: 77-1940281",
            "Bank Account: US42-PREF-7721-0018",
            "Issue Date: 2026-11-22",
            "Due Date: 2026-12-22",
            "Payment Terms: 2/10 Net 30",
        ],
        [
            ["SKU", "Description", "Qty", "UOM", "Unit Price", "Line Total"],
            ["SKU-PF-1001", "Cryogenic Check\nValve 2in", "15", "UNIT", "$200.00", "$3,000.00"],
        ],
        [
            "Subtotal: $3,000.00",
            "Tax (8%): $240.00",
            "Total Due: $3,240.00",
        ],
    )
    return po_path, grn_path, inv_path


def test_custom_pdf_single_batch_and_canonical_po_linking(api_client: TestClient, tmp_path: Path):
    po_path, grn_path, inv_path = _generate_custom_trio(tmp_path, "1001")
    prev = settings.demo_mock_ai
    settings.demo_mock_ai = True
    try:
        # Upload all 3 in one single FormData batch (Invoice, GRN, PO order)
        res = api_client.post(
            "/api/v1/documents/upload",
            files=[
                ("files", (inv_path.name, inv_path.read_bytes(), "application/pdf")),
                ("files", (grn_path.name, grn_path.read_bytes(), "application/pdf")),
                ("files", (po_path.name, po_path.read_bytes(), "application/pdf")),
            ],
        )
        assert res.status_code == 200
        uploaded = res.json()["uploaded"]
        assert [u["doc_type"] for u in uploaded] == ["PO", "GRN", "INVOICE"]
        assert uploaded[0]["doc_number"] == "PO-2026-1001"
        assert uploaded[1]["doc_number"] == "GRN-2026-1001"
        assert uploaded[2]["doc_number"] == "INV-PF-9012"
        assert uploaded[2]["line_items_count"] == 1

        case_info = uploaded[2]["cases"][0]
        assert case_info["status"] == "AUTO_APPROVED"

        detail = api_client.get(f"/api/v1/cases/{case_info['id']}").json()
        assert len(detail["documents"]["PO"]) == 1
        assert len(detail["documents"]["GRN"]) == 1
        assert len(detail["documents"]["INVOICE"]) == 1
        assert detail["net_payable_amount"] == "3240.0000"
        assert detail["discrepancy_count"] == 0
    finally:
        settings.demo_mock_ai = prev


def test_custom_pdf_reverse_sequential_retro_linking(api_client: TestClient, tmp_path: Path):
    po_path, grn_path, inv_path = _generate_custom_trio(tmp_path, "2002")
    prev = settings.demo_mock_ai
    settings.demo_mock_ai = True
    try:
        # 1. Invoice arrives alone -> INVESTIGATING (MISSING_PO)
        r1 = api_client.post(
            "/api/v1/documents/upload",
            files=[("files", (inv_path.name, inv_path.read_bytes(), "application/pdf"))],
        )
        assert r1.status_code == 200
        case_id = r1.json()["uploaded"][0]["cases"][0]["id"]
        assert r1.json()["uploaded"][0]["cases"][0]["status"] == "INVESTIGATING"

        # 2. GRN arrives second -> still waiting on PO
        r2 = api_client.post(
            "/api/v1/documents/upload",
            files=[("files", (grn_path.name, grn_path.read_bytes(), "application/pdf"))],
        )
        assert r2.status_code == 200

        # 3. PO arrives last -> retro-links both GRN + Invoice and flips to AUTO_APPROVED!
        r3 = api_client.post(
            "/api/v1/documents/upload",
            files=[("files", (po_path.name, po_path.read_bytes(), "application/pdf"))],
        )
        assert r3.status_code == 200

        detail = api_client.get(f"/api/v1/cases/{case_id}").json()
        assert detail["status"] == "AUTO_APPROVED"
        assert len(detail["documents"]["PO"]) == 1
        assert len(detail["documents"]["GRN"]) == 1
        assert len(detail["documents"]["INVOICE"]) == 1
        assert detail["net_payable_amount"] == "3240.0000"
    finally:
        settings.demo_mock_ai = prev


def test_manual_document_relink_endpoint(api_client: TestClient, tmp_path: Path):
    po_path, grn_path, inv_path = _generate_custom_trio(tmp_path, "3003")
    # Build an invoice with a blank/mismatched PO ref so it lands unlinked, then link manually
    unlinked_inv = tmp_path / "unlinked_inv.pdf"
    _build_grid_pdf(
        unlinked_inv,
        [
            "VENDOR INVOICE",
            "Invoice Number: INV-MANUAL-77",
            "Vendor: Titan Flow & Hydraulics Ltd.",
            "Issue Date: 2026-11-22",
        ],
        [
            ["SKU", "Description", "Qty", "UOM", "Unit Price", "Line Total"],
            ["SKU-PF-1001", "Cryogenic Check Valve 2in", "15", "UNIT", "$200.00", "$3,000.00"],
        ],
        ["Subtotal: $3,000.00", "Tax (8%): $240.00", "Grand Total: $3,240.00"],
    )

    api_client.post(
        "/api/v1/documents/upload",
        files=[
            ("files", (po_path.name, po_path.read_bytes(), "application/pdf")),
            ("files", (grn_path.name, grn_path.read_bytes(), "application/pdf")),
        ],
    )
    r_inv = api_client.post(
        "/api/v1/documents/upload",
        files=[("files", (unlinked_inv.name, unlinked_inv.read_bytes(), "application/pdf"))],
    )
    case_id = r_inv.json()["uploaded"][0]["cases"][0]["id"]
    assert r_inv.json()["uploaded"][0]["cases"][0]["status"] == "INVESTIGATING"

    pos = api_client.get("/api/v1/documents?doc_type=PO").json()["documents"]
    po_id = next(p["id"] for p in pos if p["doc_number"] == "PO-2026-3003")

    linked = api_client.post(
        f"/api/v1/cases/{case_id}/link-document",
        json={"document_id": po_id, "role": "PO"},
    )
    assert linked.status_code == 200
    assert linked.json()["status"] == "AUTO_APPROVED"
    assert linked.json()["linking_method"] == "MANUAL_LINK"
