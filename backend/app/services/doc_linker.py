import re
from datetime import timedelta
from decimal import Decimal
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Document, Vendor


def normalize_ref(val: str | None) -> str:
    if not val:
        return ""
    return re.sub(r"[^A-Z0-9]", "", val.upper())


def canonical_po_key(val: str | None) -> str:
    """Normalize 'PO-2026-1001', 'PO #2026-1001', and '2026-1001' to identical key '20261001'."""
    norm = normalize_ref(val)
    if not norm:
        return ""
    stripped = re.sub(r"^(?:PURCHASEORDER|PO)+", "", norm)
    return stripped if len(stripped) >= 4 else norm


def po_keys_match(a: str | None, b: str | None) -> bool:
    na = normalize_ref(a)
    nb = normalize_ref(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ca = canonical_po_key(a)
    cb = canonical_po_key(b)
    return bool(ca and cb and len(ca) >= 4 and ca == cb)


def fuzzy_ratio(a: str, b: str) -> float:
    return SequenceMatcher(None, a.strip().lower(), b.strip().lower()).ratio()


def resolve_vendor(db: Session, vendor_name_raw: str, tax_id_raw: str | None = None) -> Vendor | None:
    if tax_id_raw:
        by_tax = db.scalar(select(Vendor).where(Vendor.tax_id == tax_id_raw.strip()))
        if by_tax:
            return by_tax
    vendors = db.scalars(select(Vendor)).all()
    best: Vendor | None = None
    best_score = 0.0
    for v in vendors:
        score = fuzzy_ratio(vendor_name_raw, v.name)
        if score > best_score:
            best_score = score
            best = v
    return best if best_score >= 0.72 else None


def find_matching_po(db: Session, doc: Document) -> tuple[Document | None, str, Decimal, str]:
    """Layer 1 Document Linking: canonical PO key match first, then fuzzy (vendor, date, amount)."""
    pos = db.scalars(select(Document).where(Document.doc_type == "PO")).all()
    if not pos:
        return None, "UNLINKED", Decimal("0.000"), "No Purchase Orders ingested yet."

    if doc.po_number_ref:
        for po in pos:
            if po_keys_match(doc.po_number_ref, po.doc_number):
                return (
                    po,
                    "EXACT_PO",
                    Decimal("1.000"),
                    f"PO key match '{doc.po_number_ref}' <-> '{po.doc_number}'.",
                )

    best_po: Document | None = None
    best_score = 0.0
    best_reason = ""

    for po in pos:
        v_score = (
            1.0
            if (doc.vendor_id and po.vendor_id == doc.vendor_id)
            else fuzzy_ratio(doc.vendor_name_raw, po.vendor_name_raw)
        )
        if v_score < 0.75:
            continue

        if doc.issue_date and po.issue_date:
            if doc.issue_date < po.issue_date - timedelta(days=7) or doc.issue_date > po.issue_date + timedelta(days=90):
                continue

        if doc.doc_type in ("INVOICE", "CREDIT_NOTE") and po.grand_total > Decimal("0"):
            diff_ratio = abs(doc.grand_total - po.grand_total) / po.grand_total
            if diff_ratio > Decimal("0.35") and doc.doc_type == "INVOICE":
                continue
            amt_score = max(0.0, 1.0 - float(diff_ratio))
        else:
            amt_score = 0.8

        composite = (0.6 * v_score) + (0.4 * amt_score)
        if composite > best_score:
            best_score = composite
            best_po = po
            best_reason = (
                f"Fuzzy-inferred PO '{po.doc_number}' via vendor match ({v_score:.0%}), "
                f"date proximity, and amount proximity ({amt_score:.0%})."
            )

    if best_po and best_score >= 0.75:
        return (
            best_po,
            "FUZZY_INFERRED",
            Decimal(str(round(best_score, 3))),
            best_reason,
        )

    return None, "UNLINKED", Decimal("0.000"), "No matching Purchase Order found."


def get_po_grns(db: Session, po_doc: Document) -> list[Document]:
    grns = db.scalars(select(Document).where(Document.doc_type == "GRN")).all()
    return [g for g in grns if po_keys_match(g.po_number_ref, po_doc.doc_number)]


def get_po_credit_notes(db: Session, po_doc: Document) -> list[Document]:
    cns = db.scalars(select(Document).where(Document.doc_type == "CREDIT_NOTE")).all()
    return [c for c in cns if po_keys_match(c.po_number_ref, po_doc.doc_number)]
