import re
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Document, ReconciliationCase, Vendor
from app.schemas.document import BBox
from app.schemas.reconciliation import DiscrepancyItem


def _norm_acct(val: str | None) -> str:
    if not val:
        return ""
    return re.sub(r"[^A-Z0-9]", "", val.upper())


def _levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        return _levenshtein(b, a)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a):
        curr = [i + 1]
        for j, cb in enumerate(b):
            curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + (ca != cb)))
        prev = curr
    return prev[-1]


def _field_bbox(doc: Document, field_name: str) -> BBox | None:
    fmeta = (doc.extraction_payload or {}).get("field_metadata", {}).get(field_name)
    if isinstance(fmeta, dict) and fmeta.get("bbox"):
        return BBox.model_validate(fmeta["bbox"])
    return None


def run_fraud_and_duplicate_checks(
    db: Session,
    invoice: Document,
    po: Document | None,
    vendor: Vendor | None,
) -> tuple[list[DiscrepancyItem], Decimal]:
    """Run BEC bank account check, composite near-duplicate check, and round-number anomaly check.

    Returns (discrepancies, fraud_prevented_amount).
    """
    findings: list[DiscrepancyItem] = []
    fraud_prevented = Decimal("0.0000")

    # 1. Business Email Compromise (BEC) — Sudden Bank Account Swap vs Vendor Master
    if vendor and invoice.vendor_bank_account_raw:
        inv_acct = _norm_acct(invoice.vendor_bank_account_raw)
        master_acct = _norm_acct(vendor.bank_account_number)
        if inv_acct and master_acct and inv_acct != master_acct:
            findings.append(
                DiscrepancyItem(
                    code="BEC_BANK_MISMATCH",
                    severity="CRITICAL",
                    title="BEC Fraud Alert: Vendor Bank Account Changed",
                    explanation=(
                        f"Invoice bank account '{invoice.vendor_bank_account_raw}' does NOT match "
                        f"Vendor Master record '{vendor.bank_account_number}' for {vendor.name}. "
                        "Immediate payment freeze enforced."
                    ),
                    financial_impact=invoice.grand_total,
                    invoice_bbox=_field_bbox(invoice, "vendor_bank_account"),
                    po_bbox=_field_bbox(po, "vendor_bank_account") if po else None,
                    invoice_document_id=invoice.id,
                    po_document_id=po.id if po else None,
                    metadata={
                        "invoice_bank": invoice.vendor_bank_account_raw,
                        "master_bank": vendor.bank_account_number,
                    },
                )
            )
            fraud_prevented = max(fraud_prevented, invoice.grand_total)

    # 2. Composite Near-Duplicate & Duplicate Invoice Detection
    prior_invoices = db.scalars(
        select(Document).where(
            Document.doc_type == "INVOICE",
            Document.id != invoice.id,
        )
    ).all()

    for prior in prior_invoices:
        # Skip rejected prior attempts
        prior_case = db.scalar(select(ReconciliationCase).where(ReconciliationCase.invoice_document_id == prior.id))
        if prior_case and prior_case.status == "REJECTED":
            continue

        same_vendor = (invoice.vendor_id and prior.vendor_id == invoice.vendor_id) or (
            invoice.vendor_name_raw.strip().lower() == prior.vendor_name_raw.strip().lower()
        )
        if not same_vendor:
            continue

        amt_close = abs(invoice.grand_total - prior.grand_total) <= Decimal("0.01")
        date_close = True
        if invoice.issue_date and prior.issue_date:
            date_close = abs((invoice.issue_date - prior.issue_date).days) <= 30

        same_items = bool(invoice.line_item_hash and invoice.line_item_hash == prior.line_item_hash)
        norm_curr = _norm_acct(invoice.doc_number)
        norm_prior = _norm_acct(prior.doc_number)
        doc_num_near = _levenshtein(norm_curr, norm_prior) <= 2

        if amt_close and date_close and (same_items or doc_num_near):
            status_label = "already PAID" if prior.is_historical_paid else "already processed"
            findings.append(
                DiscrepancyItem(
                    code="NEAR_DUPLICATE_INVOICE",
                    severity="CRITICAL",
                    title=f"Near-Duplicate Invoice Detected (matches {prior.doc_number})",
                    explanation=(
                        f"Invoice '{invoice.doc_number}' (${invoice.grand_total:,.2f}) matches {status_label} "
                        f"invoice '{prior.doc_number}' (${prior.grand_total:,.2f}) from {prior.vendor_name_raw} "
                        "across vendor, amount, date window, and line-item fingerprint."
                    ),
                    financial_impact=invoice.grand_total,
                    invoice_bbox=_field_bbox(invoice, "doc_number"),
                    invoice_document_id=invoice.id,
                    metadata={
                        "matched_doc_number": prior.doc_number,
                        "matched_doc_id": prior.id,
                        "is_historical_paid": prior.is_historical_paid,
                    },
                )
            )
            fraud_prevented = max(fraud_prevented, invoice.grand_total)
            break

    # 3. Round-Number Billing Anomaly (when PO is non-round or > $1000 multiple)
    if (
        invoice.grand_total >= Decimal("1000")
        and (invoice.grand_total % Decimal("1000")) == Decimal("0")
        and po is not None
        and (po.grand_total % Decimal("1000")) != Decimal("0")
    ):
        findings.append(
            DiscrepancyItem(
                code="ROUND_NUMBER_ANOMALY",
                severity="MEDIUM",
                title="Round-Number Invoice Anomaly",
                explanation=(
                    f"Invoice grand total (${invoice.grand_total:,.2f}) is an exact $1,000 multiple "
                    f"while linked PO '{po.doc_number}' totals ${po.grand_total:,.2f}."
                ),
                financial_impact=abs(invoice.grand_total - po.grand_total),
                invoice_bbox=_field_bbox(invoice, "grand_total"),
                po_bbox=_field_bbox(po, "grand_total"),
                invoice_document_id=invoice.id,
                po_document_id=po.id,
            )
        )

    return findings, fraud_prevented
