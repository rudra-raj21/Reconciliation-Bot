import json
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import sessionmaker

from app.db.models import Document, DocumentLine, PoLineLedger, PoLineLedgerEntry, Policy, Vendor
from app.db.seed import seed_database
from app.db.session import Base
from app.schemas.document import ExtractedDocSchema
from synthetic_gen.generator import generate_all_demo_artifacts


@pytest.fixture()
def tmp_db(tmp_path: Path):
    db_file = tmp_path / "test_phase1.db"
    engine = create_engine(f"sqlite:///{db_file}", future=True)

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    with Session() as session:
        yield session, db_file


def test_exact_decimal_stores_text_in_sqlite_and_rejects_float(tmp_db):
    db, db_file = tmp_db
    v = Vendor(
        vendor_code="V-TEST",
        name="Test Vendor",
        tax_id="11-1111111",
        tier="TIER_1",
        bank_account_number="US00-1",
        bank_routing_code="0001",
        risk_score=Decimal("12.34"),
    )
    db.add(v)
    db.flush()

    doc = Document(
        sha256_hash="a" * 64,
        doc_type="INVOICE",
        doc_number="INV-DEC-1",
        vendor_id=v.id,
        vendor_name_raw="Test Vendor",
        subtotal=Decimal("100.1234"),
        tax_amount=Decimal("8.0099"),
        surcharge_total=Decimal("0.0000"),
        grand_total=Decimal("108.1333"),
        file_path="test.pdf",
    )
    db.add(doc)
    db.commit()

    # Verify raw SQLite storage type is TEXT (never REAL/float)
    conn = sqlite3.connect(str(db_file))
    row = conn.execute(
        "SELECT typeof(grand_total), grand_total FROM documents WHERE doc_number = 'INV-DEC-1'"
    ).fetchone()
    conn.close()
    assert row == ("text", "108.1333")

    # Verify float is rejected
    bad_doc = Document(
        sha256_hash="b" * 64,
        doc_type="INVOICE",
        doc_number="INV-FLOAT-BAD",
        vendor_name_raw="Test Vendor",
        grand_total=108.13,  # type: ignore[arg-type]
        file_path="bad.pdf",
    )
    db.add(bad_doc)
    with pytest.raises(StatementError):
        db.commit()
    db.rollback()


def test_seed_database_idempotent_and_historical_inv_8841(tmp_db):
    db, _ = tmp_db
    res1 = seed_database(db)
    assert res1["vendors_created"] == 4
    assert res1["policies_created"] == 3

    res2 = seed_database(db)
    assert res2["vendors_created"] == 0
    assert res2["policies_created"] == 0

    vendors = db.scalars(select(Vendor)).all()
    assert len(vendors) == 4
    apex = db.scalar(select(Vendor).where(Vendor.vendor_code == "VND-APEX"))
    assert apex is not None
    assert apex.risk_score == Decimal("28.00")

    hist_inv = db.scalar(select(Document).where(Document.doc_number == "INV-8841"))
    assert hist_inv is not None
    assert hist_inv.is_historical_paid is True
    assert hist_inv.grand_total == Decimal("6912.0000")

    policies = db.scalars(select(Policy)).all()
    assert len(policies) == 3


def test_idempotent_po_ledger_unique_constraint(tmp_db):
    db, _ = tmp_db
    seed_database(db)
    po_line = db.scalar(
        select(DocumentLine).join(Document).where(Document.doc_number == "PO-2026-884")
    )
    hist_inv = db.scalar(select(Document).where(Document.doc_number == "INV-8841"))
    ledger = db.scalar(select(PoLineLedger).where(PoLineLedger.po_line_id == po_line.id))
    assert ledger is not None

    dup_entry = PoLineLedgerEntry(
        ledger_id=ledger.id,
        po_line_id=po_line.id,
        document_id=hist_inv.id,
        entry_type="INVOICE_BILL",
        billed_qty=Decimal("40.0000"),
    )
    db.add(dup_entry)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_synthetic_generator_all_5_scenarios_and_warped_bboxes(tmp_path: Path):
    summary = generate_all_demo_artifacts(base_dir=tmp_path)
    assert summary["generated_count"] == 13

    manifest = json.loads(Path(summary["manifest_path"]).read_text(encoding="utf-8"))
    index = json.loads(Path(summary["index_path"]).read_text(encoding="utf-8"))
    assert len(manifest) == 13
    assert len(index) == 13

    for entry in manifest:
        artifact = Path(entry["file_path"])
        assert artifact.exists()
        assert artifact.stat().st_size > 1000
        gt = index[entry["sha256_hash"]]
        parsed = ExtractedDocSchema.model_validate(gt)
        assert parsed.doc_number == entry["doc_number"]

        # Verify every line bbox is valid normalized [0, 1]
        for line in parsed.line_items:
            assert line.bbox is not None
            assert 0.0 <= line.bbox.ymin < line.bbox.ymax <= 1.0
            assert 0.0 <= line.bbox.xmin < line.bbox.xmax <= 1.0

        for fname, fmeta in parsed.field_metadata.items():
            if fmeta.bbox is not None:
                assert 0.0 <= fmeta.bbox.ymin < fmeta.bbox.ymax <= 1.0, f"{entry['doc_number']} {fname}"
                assert 0.0 <= fmeta.bbox.xmin < fmeta.bbox.xmax <= 1.0, f"{entry['doc_number']} {fname}"
