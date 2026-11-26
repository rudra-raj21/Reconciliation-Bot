from decimal import Decimal
from pathlib import Path

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.db.models import ErpGlEntry, Policy, ReconciliationCase
from app.db.seed import seed_database
from app.db.session import Base
from app.services.ingestion import ingest_batch_dependency_ordered, ingest_erp_csv_or_json
from app.services.policy_engine import compile_natural_language_policy, re_evaluate_cases, re_evaluate_held_cases


def _make_session(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'policy.db'}", future=True)

    @event.listens_for(engine, "connect")
    def _pragmas(conn, _rec):
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)()


def test_nl_compiler_tier1_freight_and_safe_reevaluation(tmp_path: Path):
    db = _make_session(tmp_path)
    seed_database(db)

    ast = compile_natural_language_policy(
        "Auto-approve freight surcharges under $50 for Tier-1 vendors"
    )
    assert ast["scope"] == "SURCHARGE"
    assert ast["action"] == "AUTO_APPROVE"
    fields = {c["field"] for c in ast["conditions"]}
    assert "vendor.tier" in fields
    assert "surcharge.category" in fields
    assert "surcharge.amount" in fields

    # Ingest Scenario 5 PO, GRN, Invoice ($42 express freight for Tier-1 Precision Fluidics)
    docs_json = """
    [
      {
        "doc_type": "PO", "doc_number": "PO-POL-5", "po_number": "PO-POL-5",
        "vendor_name": "Precision Fluidics Corp.", "issue_date": "2026-11-19",
        "payment_terms": "2/10 Net 30", "subtotal": "5000.00", "tax_amount": "400.00", "grand_total": "5400.00",
        "line_items": [{"line_id": "L1", "sku": "SKU-PF-550", "description": "Cryo Valve", "quantity": "25", "uom": "UNIT", "unit_price": "200.00", "line_total": "5000.00"}]
      },
      {
        "doc_type": "GRN", "doc_number": "GRN-POL-5", "po_number": "PO-POL-5",
        "vendor_name": "Precision Fluidics Corp.", "issue_date": "2026-11-22",
        "line_items": [{"line_id": "L1", "sku": "SKU-PF-550", "description": "Cryo Valve", "quantity": "25", "accepted_quantity": "25", "rejected_quantity": "0", "uom": "UNIT"}]
      },
      {
        "doc_type": "INVOICE", "doc_number": "INV-POL-5", "po_number": "PO-POL-5",
        "vendor_name": "Precision Fluidics Corp.", "issue_date": "2026-11-23",
        "payment_terms": "2/10 Net 30", "subtotal": "5000.00", "tax_amount": "400.00", "grand_total": "5442.00",
        "line_items": [{"line_id": "L1", "sku": "SKU-PF-550", "description": "Cryo Valve", "quantity": "25", "uom": "UNIT", "unit_price": "200.00", "line_total": "5000.00"}],
        "surcharges": [{"description": "Express Freight", "category": "FREIGHT", "amount": "42.00"}]
      },
      {
        "doc_type": "INVOICE", "doc_number": "INV-8841A", "po_number": "PO-2026-884",
        "vendor_name": "Meridian Precision Parts Inc.", "vendor_tax_id": "33-8472910",
        "vendor_bank_account": "US99-FRAUD-9901-7777", "issue_date": "2026-11-21",
        "payment_terms": "Net 30", "subtotal": "6400.00", "tax_amount": "512.00", "grand_total": "6912.00",
        "line_items": [{"line_id": "L1", "sku": "SKU-MP-404", "description": "CNC Machined Titanium Flange Ring 40mm", "quantity": "40", "uom": "UNIT", "unit_price": "160.00", "line_total": "6400.00"}]
      }
    ]
    """
    ingest_erp_csv_or_json(db, docs_json, "json")

    c5 = db.scalar(select(ReconciliationCase).where(ReconciliationCase.case_number == "CASE-INV-POL-5"))
    c4 = db.scalar(select(ReconciliationCase).where(ReconciliationCase.case_number == "CASE-INV-8841A"))
    assert c5.status == "QUARANTINED"
    assert c4.status == "QUARANTINED"

    # Save & activate NL policy
    db.add(
        Policy(
            name="Tier-1 Freight <= $50",
            natural_language_rule="Auto-approve freight surcharges under $50 for Tier-1 vendors",
            compiled_rule_json=ast,
            is_active=True,
            created_by="Finance Manager",
        )
    )
    db.commit()

    # Re-evaluate: c5 flips to AUTO_APPROVED, c4 MUST remain QUARANTINED
    res = re_evaluate_held_cases(db)
    assert res["flipped_count"] == 1
    assert "CASE-INV-8841A" in res["skipped_fraud_cases"]

    db.refresh(c5)
    db.refresh(c4)
    assert c5.status == "AUTO_APPROVED"
    assert c4.status == "QUARANTINED"

    # Second re-evaluation keeps exactly 1 GL entry
    re_evaluate_held_cases(db)
    gls = db.scalars(select(ErpGlEntry).where(ErpGlEntry.case_id == c5.id)).all()
    assert len(gls) == 1
    assert gls[0].amount == Decimal("5442.0000")


def test_set4_custom_pdf_freight_surcharge_policy_reevaluation(tmp_path: Path):
    db = _make_session(tmp_path)
    seed_database(db)

    def _pdf(path: Path, lines: list[str]) -> bytes:
        c = canvas.Canvas(str(path), pagesize=letter)
        y = 750
        for ln in lines:
            c.drawString(42, y, ln)
            y -= 18
        c.showPage()
        c.save()
        return path.read_bytes()

    po_bytes = _pdf(
        tmp_path / "PO-2026-5404.pdf",
        [
            "PURCHASE ORDER",
            "Vendor: Precision Fluidics Corp.",
            "Tax ID: US-TAX-94-8821044",
            "PO Number: PO-2026-5404",
            "Issue Date: 2026-11-13",
            "Payment Terms: Net 30",
            "PF-FLT-700 High-Pressure Inline Filter Element 50 EA $30.00 $1,500.00",
            "Subtotal: $1,500.00",
            "Tax (8%): $120.00",
            "Grand Total: $1,620.00",
        ],
    )
    grn_bytes = _pdf(
        tmp_path / "GRN-2026-5404.pdf",
        [
            "GOODS RECEIPT NOTE",
            "Vendor: Precision Fluidics Corp.",
            "GRN Number: GRN-2026-5404",
            "PO Reference: PO-2026-5404",
            "Receipt Date: 2026-11-17",
            "SKU Description Received Qty Accepted Qty Rejected Qty UOM",
            "PF-FLT-700 High-Pressure Inline Filter Element 50 50 0 EA",
        ],
    )
    inv_bytes = _pdf(
        tmp_path / "INV-2026-5404.pdf",
        [
            "VENDOR INVOICE",
            "From Vendor: Precision Fluidics Corp.",
            "Tax ID: US-TAX-94-8821044",
            "Invoice Number: INV-2026-5404",
            "PO Reference: PO-2026-5404",
            "Issue Date: 2026-11-18",
            "Payment Terms: Net 30",
            "Bank Account: US42-PREF-7721-0018",
            "PF-FLT-700 High-Pressure Inline Filter Element 50 EA $30.00 $1,500.00",
            "Subtotal: $1,500.00",
            "Tax (8%): $120.00",
            "Express Freight Charge: $38.00",
            "Grand Total: $1,658.00",
        ],
    )

    ingest_batch_dependency_ordered(
        db,
        [
            {"filename": "INV-2026-5404.pdf", "bytes": inv_bytes, "mime_type": "application/pdf"},
            {"filename": "GRN-2026-5404.pdf", "bytes": grn_bytes, "mime_type": "application/pdf"},
            {"filename": "PO-2026-5404.pdf", "bytes": po_bytes, "mime_type": "application/pdf"},
        ],
    )

    c5404 = db.scalar(select(ReconciliationCase).where(ReconciliationCase.case_number == "CASE-INV-2026-5404"))
    assert c5404 is not None
    assert c5404.status == "QUARANTINED"
    assert c5404.vendor_id is not None
    assert c5404.discrepancies_json[0]["code"] == "UNPLANNED_SURCHARGE"

    ast = compile_natural_language_policy("Auto-approve freight surcharges under $50 for Tier-1 vendors")
    assert ast["priority"] == 150
    db.add(
        Policy(
            name="Tier-1 Freight < $50",
            natural_language_rule="Auto-approve freight surcharges under $50 for Tier-1 vendors",
            compiled_rule_json=ast,
            is_active=True,
            created_by="Finance Manager",
        )
    )
    db.commit()

    res = re_evaluate_held_cases(db)
    assert res["flipped_count"] == 1
    assert res["flipped_cases"][0]["case_number"] == "CASE-INV-2026-5404"

    db.refresh(c5404)
    assert c5404.status == "AUTO_APPROVED"
    assert c5404.discrepancies_json == []
    assert c5404.net_payable_amount == Decimal("1658.0000")


def test_bidirectional_demotion_invoice_total_and_stricter_freight_rule(tmp_path: Path):
    db = _make_session(tmp_path)
    seed_database(db)

    # 1. Ingest clean Tier-1 invoice totaling $4,104.00 (AUTO_APPROVED + GL posted)
    #    AND Tier-1 $38.00 freight invoice initially approved via <$50 rule
    docs_json = """
    [
      {
        "doc_type": "PO", "doc_number": "PO-BIDIR-1", "po_number": "PO-BIDIR-1",
        "vendor_name": "Precision Fluidics Corp.", "issue_date": "2026-11-18",
        "payment_terms": "2/10 Net 30", "subtotal": "3800.00", "tax_amount": "304.00", "grand_total": "4104.00",
        "line_items": [{"line_id": "L1", "sku": "SKU-B1", "description": "Check Valve", "quantity": "38", "uom": "UNIT", "unit_price": "100.00", "line_total": "3800.00"}]
      },
      {
        "doc_type": "GRN", "doc_number": "GRN-BIDIR-1", "po_number": "PO-BIDIR-1",
        "vendor_name": "Precision Fluidics Corp.", "issue_date": "2026-11-20",
        "line_items": [{"line_id": "L1", "sku": "SKU-B1", "description": "Check Valve", "quantity": "38", "accepted_quantity": "38", "rejected_quantity": "0", "uom": "UNIT"}]
      },
      {
        "doc_type": "INVOICE", "doc_number": "INV-BIDIR-1", "po_number": "PO-BIDIR-1",
        "vendor_name": "Precision Fluidics Corp.", "issue_date": "2026-11-22",
        "payment_terms": "2/10 Net 30", "subtotal": "3800.00", "tax_amount": "304.00", "grand_total": "4104.00",
        "line_items": [{"line_id": "L1", "sku": "SKU-B1", "description": "Check Valve", "quantity": "38", "uom": "UNIT", "unit_price": "100.00", "line_total": "3800.00"}]
      },
      {
        "doc_type": "PO", "doc_number": "PO-BIDIR-2", "po_number": "PO-BIDIR-2",
        "vendor_name": "Precision Fluidics Corp.", "issue_date": "2026-11-18",
        "payment_terms": "Net 30", "subtotal": "1500.00", "tax_amount": "120.00", "grand_total": "1620.00",
        "line_items": [{"line_id": "L1", "sku": "SKU-B2", "description": "Inline Filter", "quantity": "50", "uom": "UNIT", "unit_price": "30.00", "line_total": "1500.00"}]
      },
      {
        "doc_type": "GRN", "doc_number": "GRN-BIDIR-2", "po_number": "PO-BIDIR-2",
        "vendor_name": "Precision Fluidics Corp.", "issue_date": "2026-11-20",
        "line_items": [{"line_id": "L1", "sku": "SKU-B2", "description": "Inline Filter", "quantity": "50", "accepted_quantity": "50", "rejected_quantity": "0", "uom": "UNIT"}]
      },
      {
        "doc_type": "INVOICE", "doc_number": "INV-BIDIR-2", "po_number": "PO-BIDIR-2",
        "vendor_name": "Precision Fluidics Corp.", "issue_date": "2026-11-22",
        "payment_terms": "Net 30", "subtotal": "1500.00", "tax_amount": "120.00", "grand_total": "1658.00",
        "line_items": [{"line_id": "L1", "sku": "SKU-B2", "description": "Inline Filter", "quantity": "50", "uom": "UNIT", "unit_price": "30.00", "line_total": "1500.00"}],
        "surcharges": [{"description": "Express Freight Charge", "category": "FREIGHT", "amount": "38.00"}]
      }
    ]
    """
    # Activate permissive Tier-1 freight <$50 rule first so INV-BIDIR-2 starts AUTO_APPROVED
    perm_ast = compile_natural_language_policy("Auto-approve freight surcharges under $50 for Tier-1 vendors")
    db.add(
        Policy(
            name="Permissive Tier-1 Freight < $50",
            natural_language_rule="Auto-approve freight surcharges under $50 for Tier-1 vendors",
            compiled_rule_json=perm_ast,
            is_active=True,
            created_by="Finance Manager",
        )
    )
    db.commit()

    ingest_erp_csv_or_json(db, docs_json, "json")
    c1 = db.scalar(select(ReconciliationCase).where(ReconciliationCase.case_number == "CASE-INV-BIDIR-1"))
    c2 = db.scalar(select(ReconciliationCase).where(ReconciliationCase.case_number == "CASE-INV-BIDIR-2"))
    assert c1.status == "AUTO_APPROVED"
    assert c2.status == "AUTO_APPROVED"
    assert db.scalar(select(ErpGlEntry).where(ErpGlEntry.case_id == c1.id)) is not None
    assert db.scalar(select(ErpGlEntry).where(ErpGlEntry.case_id == c2.id)) is not None

    # 2. Add stricter INVOICE_TOTAL rule: >$4,000 for Tier-1 vendors -> demotes c1 ONLY
    tot_ast = compile_natural_language_policy("Quarantine any invoice with a grand total over $4,000 for Tier-1 vendors")
    assert tot_ast["scope"] == "INVOICE_TOTAL"
    assert tot_ast["action"] == "QUARANTINE"
    assert tot_ast["priority"] == 200
    assert {"field": "invoice.grand_total", "op": ">", "value": "4000.00"} in tot_ast["conditions"]

    db.add(
        Policy(
            name="Cap Tier-1 Total > $4,000",
            natural_language_rule="Quarantine any invoice with a grand total over $4,000 for Tier-1 vendors",
            compiled_rule_json=tot_ast,
            is_active=True,
            created_by="Finance Manager",
        )
    )
    db.commit()

    res1 = re_evaluate_cases(db, include_approved=True)
    assert len(res1["demoted_to_quarantined"]) == 1
    assert res1["demoted_to_quarantined"][0]["case_number"] == "CASE-INV-BIDIR-1"

    db.refresh(c1)
    db.refresh(c2)
    assert c1.status == "QUARANTINED"
    assert c1.discount_eligible_amount == Decimal("0.0000")
    assert any(d["code"] == "POLICY_VIOLATION" for d in c1.discrepancies_json)
    assert db.scalar(select(ErpGlEntry).where(ErpGlEntry.case_id == c1.id)) is None
    assert c2.status == "AUTO_APPROVED"

    # 3. Add stricter freight rule: freight > $25 for Tier-1 vendors -> priority 200 beats 150 -> demotes c2!
    tight_ast = compile_natural_language_policy("Quarantine freight surcharges over $25 for Tier-1 vendors")
    assert tight_ast["scope"] == "SURCHARGE"
    assert tight_ast["action"] == "QUARANTINE"
    assert tight_ast["priority"] == 200
    db.add(
        Policy(
            name="Strict Tier-1 Freight > $25",
            natural_language_rule="Quarantine freight surcharges over $25 for Tier-1 vendors",
            compiled_rule_json=tight_ast,
            is_active=True,
            created_by="Finance Manager",
        )
    )
    db.commit()

    res2 = re_evaluate_cases(db, include_approved=True)
    assert len(res2["demoted_to_quarantined"]) == 1
    assert res2["demoted_to_quarantined"][0]["case_number"] == "CASE-INV-BIDIR-2"

    db.refresh(c2)
    assert c2.status == "QUARANTINED"
    assert any(d["code"] == "POLICY_VIOLATION" for d in c2.discrepancies_json)
    assert db.scalar(select(ErpGlEntry).where(ErpGlEntry.case_id == c2.id)) is None

    # 4. Deactivate both restrictive rules (is_active=False) -> re-evaluate skips inactive rules & restores AUTO_APPROVED!
    for pol in db.scalars(select(Policy).where(Policy.name.in_(["Cap Tier-1 Total > $4,000", "Strict Tier-1 Freight > $25"]))).all():
        pol.is_active = False
    db.commit()

    res3 = re_evaluate_cases(db, include_approved=True)
    assert len(res3["promoted_to_approved"]) == 2
    db.refresh(c1)
    db.refresh(c2)
    assert c1.status == "AUTO_APPROVED"
    assert c2.status == "AUTO_APPROVED"
    assert db.scalar(select(ErpGlEntry).where(ErpGlEntry.case_id == c1.id)) is not None
    assert db.scalar(select(ErpGlEntry).where(ErpGlEntry.case_id == c2.id)) is not None
