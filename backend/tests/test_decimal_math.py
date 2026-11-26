from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.db.models import Document, PoLineLedger, PoLineLedgerEntry
from app.db.seed import seed_database
from app.db.session import Base
from app.schemas.document import BBox, ExtractedDocSchema
from app.services.idp_extractor import _normalize_gemini_bboxes
from app.services.ingestion import ingest_erp_csv_or_json
from app.services.reconciliation_engine import reconcile_invoice_case
from app.services.uom_normalizer import normalize_line_uom


def _make_session(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'math.db'}", future=True)

    @event.listens_for(engine, "connect")
    def _pragmas(conn, _rec):
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)()


def test_uom_conversion_decimal_precision():
    res = normalize_line_uom(
        quantity=Decimal("5"),
        unit_price=Decimal("1020.00"),
        uom_raw="BOX (12 units/box)",
        description="2-inch Hyd. Valve Type-A",
        explicit_pack_factor=Decimal("12"),
    )
    assert res["pack_factor"] == Decimal("12")
    assert res["normalized_uom"] == "UNIT"
    assert res["normalized_qty"] == Decimal("60.0000")
    assert res["normalized_unit_price"] == Decimal("85.0000")


def test_gemini_1000_bbox_normalization():
    raw = {
        "doc_type": "INVOICE",
        "doc_number": "INV-G1",
        "vendor_name": "Acme",
        "subtotal": "100.00",
        "tax_amount": "0.00",
        "grand_total": "100.00",
        "line_items": [
            {
                "line_id": "L1",
                "description": "Valve",
                "quantity": "1",
                "unit_price": "100.00",
                "line_total": "100.00",
                "bbox": [250, 100, 500, 900],
            }
        ],
        "field_metadata": {
            "doc_number": {"value": "INV-G1", "confidence": "0.95", "bbox": [50, 600, 100, 950]}
        },
    }
    norm = _normalize_gemini_bboxes(raw)
    parsed = ExtractedDocSchema.model_validate(norm)
    assert parsed.line_items[0].bbox == BBox(page_number=1, ymin=0.25, xmin=0.1, ymax=0.5, xmax=0.9)
    assert parsed.field_metadata["doc_number"].bbox == BBox(page_number=1, ymin=0.05, xmin=0.6, ymax=0.1, xmax=0.95)


def test_out_of_order_ingestion_and_zero_drift_ledger(tmp_path: Path):
    db = _make_session(tmp_path)
    seed_database(db)

    # 1. Ingest Invoice FIRST (before PO and GRN exist) -> INVESTIGATING (MISSING_PO)
    inv_json = """
    [{
      "doc_type": "INVOICE",
      "doc_number": "INV-OOO-1",
      "po_number": "PO-OOO-1",
      "vendor_name": "Precision Fluidics Corp.",
      "issue_date": "2026-11-23",
      "payment_terms": "2/10 Net 30",
      "subtotal": "1000.00",
      "tax_amount": "80.00",
      "grand_total": "1080.00",
      "line_items": [{
        "line_id": "L1", "sku": "SKU-OOO", "description": "Valve X",
        "quantity": "10", "uom": "UNIT", "unit_price": "100.00", "line_total": "1000.00"
      }]
    }]
    """
    _, inv_cases = ingest_erp_csv_or_json(db, inv_json, "json")[0]
    assert inv_cases[0].status == "INVESTIGATING"
    assert inv_cases[0].discrepancies_json[0]["code"] == "MISSING_PO"

    # 2. Ingest PO SECOND -> transitions case to INVESTIGATING (MISSING_GRN)
    po_json = """
    [{
      "doc_type": "PO",
      "doc_number": "PO-OOO-1",
      "po_number": "PO-OOO-1",
      "vendor_name": "Precision Fluidics Corp.",
      "issue_date": "2026-11-18",
      "payment_terms": "2/10 Net 30",
      "subtotal": "1000.00",
      "tax_amount": "80.00",
      "grand_total": "1080.00",
      "line_items": [{
        "line_id": "L1", "sku": "SKU-OOO", "description": "Valve X",
        "quantity": "10", "uom": "UNIT", "unit_price": "100.00", "line_total": "1000.00"
      }]
    }]
    """
    _, po_cases = ingest_erp_csv_or_json(db, po_json, "json")[0]
    assert po_cases[0].status == "INVESTIGATING"
    assert po_cases[0].discrepancies_json[0]["code"] == "MISSING_GRN"

    # 3. Ingest GRN THIRD -> auto-reconciles to AUTO_APPROVED
    grn_json = """
    [{
      "doc_type": "GRN",
      "doc_number": "GRN-OOO-1",
      "po_number": "PO-OOO-1",
      "vendor_name": "Precision Fluidics Corp.",
      "issue_date": "2026-11-21",
      "line_items": [{
        "line_id": "L1", "sku": "SKU-OOO", "description": "Valve X",
        "quantity": "10", "accepted_quantity": "10", "rejected_quantity": "0", "uom": "UNIT"
      }]
    }]
    """
    _, grn_cases = ingest_erp_csv_or_json(db, grn_json, "json")[0]
    assert grn_cases[0].status == "AUTO_APPROVED"

    # 4. Re-evaluate the invoice twice -> PoLineLedger MUST remain exact (no double counting!)
    inv_doc = db.scalar(select(Document).where(Document.doc_number == "INV-OOO-1"))
    reconcile_invoice_case(db, inv_doc)
    reconcile_invoice_case(db, inv_doc)

    ledger = db.scalar(select(PoLineLedger).where(PoLineLedger.sku == "SKU-OOO"))
    assert ledger is not None
    assert ledger.cumulative_billed_qty == Decimal("10.0000")
    assert ledger.cumulative_accepted_qty == Decimal("10.0000")
    entries = db.scalars(select(PoLineLedgerEntry).where(PoLineLedgerEntry.ledger_id == ledger.id)).all()
    assert len(entries) == 2  # 1 GRN_RECEIPT + 1 INVOICE_BILL
