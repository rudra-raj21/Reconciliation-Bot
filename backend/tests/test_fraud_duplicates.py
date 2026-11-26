from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.db.seed import seed_database
from app.db.session import Base
from app.services.ingestion import ingest_erp_csv_or_json


def _make_session(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'fraud.db'}", future=True)

    @event.listens_for(engine, "connect")
    def _pragmas(conn, _rec):
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)()


def test_bec_bank_swap_and_near_duplicate_inv_8841a(tmp_path: Path):
    db = _make_session(tmp_path)
    seed_database(db)

    fraud_inv = """
    [{
      "doc_type": "INVOICE",
      "doc_number": "INV-8841A",
      "po_number": "PO-2026-884",
      "vendor_name": "Meridian Precision Parts Inc.",
      "vendor_tax_id": "33-8472910",
      "vendor_bank_account": "US99-FRAUD-9901-7777",
      "issue_date": "2026-11-21",
      "payment_terms": "Net 30",
      "subtotal": "6400.00",
      "tax_amount": "512.00",
      "grand_total": "6912.00",
      "line_items": [{
        "line_id": "L1", "sku": "SKU-MP-404",
        "description": "CNC Machined Titanium Flange Ring 40mm",
        "quantity": "40", "uom": "UNIT", "unit_price": "160.00", "line_total": "6400.00"
      }]
    }]
    """
    _, cases = ingest_erp_csv_or_json(db, fraud_inv, "json")[0]
    assert len(cases) == 1
    case = cases[0]
    assert case.status == "QUARANTINED"
    assert case.fraud_prevented_amount == Decimal("6912.0000")
    codes = {d["code"] for d in case.discrepancies_json}
    assert "BEC_BANK_MISMATCH" in codes
    assert "NEAR_DUPLICATE_INVOICE" in codes
