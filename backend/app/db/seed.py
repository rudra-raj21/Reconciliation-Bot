import hashlib
import json
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    Document,
    DocumentLine,
    PoLineLedger,
    PoLineLedgerEntry,
    Policy,
    ReconciliationCase,
    Vendor,
)


def compute_line_item_hash(items: list[tuple[str, Decimal, Decimal]]) -> str:
    """Deterministic composite hash over normalized (description_or_sku, qty, unit_price)."""
    canonical = sorted(
        [
            [
                key.strip().upper(),
                format(qty.quantize(Decimal("0.0001")), "f"),
                format(price.quantize(Decimal("0.0001")), "f"),
            ]
            for key, qty, price in items
        ]
    )
    raw = json.dumps(canonical, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def seed_database(db: Session) -> dict[str, int]:
    """Idempotently seed Vendor Master, Baseline Policies, and Historical Paid INV-8841."""
    vendors_created = 0
    policies_created = 0

    vendor_specs = [
        {
            "vendor_code": "VND-PREF",
            "name": "Precision Fluidics Corp.",
            "tax_id": "77-1940281",
            "tier": "TIER_1",
            "bank_account_number": "US42-PREF-7721-0018",
            "bank_routing_code": "021000021",
            "historical_invoice_count": 48,
            "historical_discrepancy_count": 1,
            "risk_score": Decimal("2.08"),
        },
        {
            "vendor_code": "VND-TITN",
            "name": "Titan Flow & Hydraulics Ltd.",
            "tax_id": "51-6039218",
            "tier": "STANDARD",
            "bank_account_number": "US19-TITN-3302-8840",
            "bank_routing_code": "071000013",
            "historical_invoice_count": 19,
            "historical_discrepancy_count": 1,
            "risk_score": Decimal("5.26"),
        },
        {
            "vendor_code": "VND-APEX",
            "name": "Apex Industrial Supply Co.",
            "tax_id": "94-3829104",
            "tier": "TIER_2",
            "bank_account_number": "US88-APEX-4410-9921",
            "bank_routing_code": "121000358",
            "historical_invoice_count": 25,
            "historical_discrepancy_count": 7,
            "risk_score": Decimal("28.00"),
        },
        {
            "vendor_code": "VND-MERD",
            "name": "Meridian Precision Parts Inc.",
            "tax_id": "33-8472910",
            "tier": "TIER_2",
            "bank_account_number": "US64-MERD-5590-1120",
            "bank_routing_code": "026009593",
            "historical_invoice_count": 14,
            "historical_discrepancy_count": 2,
            "risk_score": Decimal("14.29"),
        },
    ]

    vendor_map: dict[str, Vendor] = {}
    for spec in vendor_specs:
        existing = db.scalar(select(Vendor).where(Vendor.vendor_code == spec["vendor_code"]))
        if not existing:
            existing = Vendor(**spec)
            db.add(existing)
            db.flush()
            vendors_created += 1
        vendor_map[spec["vendor_code"]] = existing

    baseline_policies = [
        {
            "name": "Baseline Unit Price Tolerance (2% / $15)",
            "natural_language_rule": "Auto-approve line item unit price variances within 2% or $15.00.",
            "compiled_rule_json": {
                "scope": "PRICE_VARIANCE",
                "conditions": [
                    {"field": "variance.pct", "op": "<=", "value": "2.00"},
                    {"field": "variance.abs_amount", "op": "<=", "value": "15.00"},
                ],
                "action": "AUTO_APPROVE",
                "priority": 10,
            },
            "is_active": True,
            "created_by": "system",
        },
        {
            "name": "Strict Unplanned Surcharge Gate ($0 Default)",
            "natural_language_rule": "Quarantine any unplanned ancillary surcharge (freight, customs, fuel, rush) absent from the PO.",
            "compiled_rule_json": {
                "scope": "SURCHARGE",
                "conditions": [
                    {"field": "surcharge.amount", "op": ">", "value": "0.00"},
                ],
                "action": "QUARANTINE",
                "priority": 100,
            },
            "is_active": True,
            "created_by": "system",
        },
        {
            "name": "CFO Approval Gate (> $500 Variance)",
            "natural_language_rule": "Require CFO approval and quarantine any invoice variance exceeding $500.00.",
            "compiled_rule_json": {
                "scope": "TOTAL_VARIANCE",
                "conditions": [
                    {"field": "variance.abs_amount", "op": ">", "value": "500.00"},
                ],
                "action": "REQUIRE_CFO_APPROVAL",
                "priority": 200,
            },
            "is_active": True,
            "created_by": "system",
        },
    ]

    for pol in baseline_policies:
        existing_pol = db.scalar(select(Policy).where(Policy.name == pol["name"]))
        if not existing_pol:
            db.add(Policy(**pol))
            policies_created += 1
        elif existing_pol.created_by == "system":
            existing_pol.compiled_rule_json = pol["compiled_rule_json"]

    # Seed pre-paid historical invoice INV-8841 for Scenario 4 (Fraud & Duplicate Trap)
    meridian = vendor_map["VND-MERD"]
    hist_inv_hash = hashlib.sha256(b"HIST_INV_8841_MERIDIAN_SEED").hexdigest()
    existing_hist = db.scalar(select(Document).where(Document.sha256_hash == hist_inv_hash))
    if not existing_hist:
        hist_po_hash = hashlib.sha256(b"HIST_PO_8841_MERIDIAN_SEED").hexdigest()
        hist_po = Document(
            sha256_hash=hist_po_hash,
            doc_type="PO",
            doc_number="PO-2026-884",
            po_number_ref="PO-2026-884",
            vendor_id=meridian.id,
            vendor_name_raw=meridian.name,
            vendor_tax_id_raw=meridian.tax_id,
            vendor_bank_account_raw=meridian.bank_account_number,
            issue_date=date(2026, 11, 1),
            payment_terms="Net 30",
            currency="USD",
            subtotal=Decimal("6400.0000"),
            tax_amount=Decimal("512.0000"),
            surcharge_total=Decimal("0.0000"),
            grand_total=Decimal("6912.0000"),
            file_path="seeded://PO-2026-884.pdf",
            mime_type="application/pdf",
            page_count=1,
            ingestion_channel="ERP",
            avg_confidence=Decimal("1.000"),
            extraction_payload={"seeded": True},
            line_item_hash=compute_line_item_hash([("SKU-MP-404", Decimal("40"), Decimal("160.00"))]),
            scenario_tag="scenario_4_seed",
            is_historical_paid=True,
        )
        db.add(hist_po)
        db.flush()

        hist_po_line = DocumentLine(
            document_id=hist_po.id,
            line_index=1,
            sku="SKU-MP-404",
            description="CNC Machined Titanium Flange Ring 40mm",
            quantity=Decimal("40.0000"),
            uom_raw="UNIT",
            pack_factor=Decimal("1.0000"),
            normalized_uom="UNIT",
            normalized_qty=Decimal("40.0000"),
            unit_price=Decimal("160.0000"),
            normalized_unit_price=Decimal("160.0000"),
            line_total=Decimal("6400.0000"),
            confidence=Decimal("1.000"),
            bbox_json={"page_number": 1, "ymin": 0.4, "xmin": 0.08, "ymax": 0.45, "xmax": 0.92},
        )
        db.add(hist_po_line)
        db.flush()

        item_hash = compute_line_item_hash([("CNC MACHINED TITANIUM FLANGE RING 40MM", Decimal("40"), Decimal("160.00"))])
        hist_inv = Document(
            sha256_hash=hist_inv_hash,
            doc_type="INVOICE",
            doc_number="INV-8841",
            po_number_ref="PO-2026-884",
            vendor_id=meridian.id,
            vendor_name_raw=meridian.name,
            vendor_tax_id_raw=meridian.tax_id,
            vendor_bank_account_raw=meridian.bank_account_number,
            issue_date=date(2026, 11, 14),
            due_date=date(2026, 12, 14),
            payment_terms="Net 30",
            currency="USD",
            subtotal=Decimal("6400.0000"),
            tax_amount=Decimal("512.0000"),
            surcharge_total=Decimal("0.0000"),
            grand_total=Decimal("6912.0000"),
            file_path="seeded://INV-8841.pdf",
            mime_type="application/pdf",
            page_count=1,
            ingestion_channel="ERP",
            avg_confidence=Decimal("1.000"),
            extraction_payload={"seeded": True},
            line_item_hash=item_hash,
            scenario_tag="scenario_4_seed",
            is_historical_paid=True,
        )
        db.add(hist_inv)
        db.flush()

        db.add(
            DocumentLine(
                document_id=hist_inv.id,
                line_index=1,
                sku="SKU-MP-404",
                description="CNC Machined Titanium Flange Ring 40mm",
                quantity=Decimal("40.0000"),
                uom_raw="UNIT",
                pack_factor=Decimal("1.0000"),
                normalized_uom="UNIT",
                normalized_qty=Decimal("40.0000"),
                unit_price=Decimal("160.0000"),
                normalized_unit_price=Decimal("160.0000"),
                line_total=Decimal("6400.0000"),
                confidence=Decimal("1.000"),
                bbox_json={"page_number": 1, "ymin": 0.4, "xmin": 0.08, "ymax": 0.45, "xmax": 0.92},
            )
        )

        ledger = PoLineLedger(
            po_document_id=hist_po.id,
            po_line_id=hist_po_line.id,
            sku="SKU-MP-404",
            ordered_qty=Decimal("40.0000"),
            cumulative_received_qty=Decimal("40.0000"),
            cumulative_accepted_qty=Decimal("40.0000"),
            cumulative_rejected_qty=Decimal("0.0000"),
            cumulative_billed_qty=Decimal("40.0000"),
            cumulative_credited_qty=Decimal("0.0000"),
            po_unit_price=Decimal("160.0000"),
        )
        db.add(ledger)
        db.flush()

        db.add_all(
            [
                PoLineLedgerEntry(
                    ledger_id=ledger.id,
                    po_line_id=hist_po_line.id,
                    document_id=hist_po.id,
                    entry_type="GRN_RECEIPT",
                    received_qty=Decimal("40.0000"),
                    accepted_qty=Decimal("40.0000"),
                    rejected_qty=Decimal("0.0000"),
                ),
                PoLineLedgerEntry(
                    ledger_id=ledger.id,
                    po_line_id=hist_po_line.id,
                    document_id=hist_inv.id,
                    entry_type="INVOICE_BILL",
                    billed_qty=Decimal("40.0000"),
                ),
            ]
        )

        db.add(
            ReconciliationCase(
                case_number="CASE-HIST-8841",
                invoice_document_id=hist_inv.id,
                po_document_id=hist_po.id,
                vendor_id=meridian.id,
                status="AUTO_APPROVED",
                linking_method="EXACT_PO",
                original_billed_total=Decimal("6912.0000"),
                credit_adjusted_total=Decimal("0.0000"),
                net_payable_amount=Decimal("6912.0000"),
                variance_amount=Decimal("0.0000"),
                root_cause_summary="Historical paid baseline invoice INV-8841 (fully settled).",
                scenario_tag="scenario_4_seed",
            )
        )

    db.commit()
    return {"vendors_created": vendors_created, "policies_created": policies_created}
