import csv
import hashlib
import io
import json
import mimetypes
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import CaseLinkedDocument, Document, DocumentLine, ReconciliationCase
from app.db.seed import compute_line_item_hash
from app.schemas.document import ExtractedDocSchema
from app.services.doc_linker import resolve_vendor
from app.services.idp_extractor import extract_document
from app.services.reconciliation_engine import trigger_reconciliation_for_document
from app.services.state_machine import record_audit_event
from app.services.uom_normalizer import normalize_line_uom


_DOC_DEPENDENCY_ORDER = {
    "PO": 0,
    "GRN": 1,
    "INVOICE": 2,
    "CREDIT_NOTE": 3,
}


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _persist_extracted_document(
    db: Session,
    *,
    extracted: ExtractedDocSchema,
    sha256_hash: str,
    file_path: str,
    mime_type: str,
    ingestion_channel: str,
    scenario_tag: str | None = None,
) -> Document:
    vendor = resolve_vendor(db, extracted.vendor_name, extracted.vendor_tax_id)

    confs = [ln.confidence for ln in extracted.line_items] + [
        fm.confidence for fm in extracted.field_metadata.values()
    ]
    avg_conf = (
        (sum(confs, Decimal("0")) / Decimal(len(confs))).quantize(Decimal("0.001"))
        if confs
        else Decimal("1.000")
    )

    surcharge_total = sum((s.amount for s in extracted.surcharges), Decimal("0.0000"))

    norm_lines_payload: list[dict[str, Any]] = []
    hash_tuples: list[tuple[str, Decimal, Decimal]] = []

    for idx, item in enumerate(extracted.line_items, start=1):
        uom_info = normalize_line_uom(
            item.quantity,
            item.unit_price,
            item.uom,
            item.description,
            item.pack_factor,
        )
        norm_qty = uom_info["normalized_qty"]
        norm_price = uom_info["normalized_unit_price"]
        assert isinstance(norm_qty, Decimal) and isinstance(norm_price, Decimal)

        hash_tuples.append((item.description, norm_qty, norm_price))
        norm_lines_payload.append(
            {
                "line_index": idx,
                "sku": item.sku,
                "description": item.description,
                "quantity": item.quantity,
                "accepted_quantity": item.accepted_quantity,
                "rejected_quantity": item.rejected_quantity,
                "rejection_reason": item.rejection_reason,
                "uom_raw": item.uom,
                "pack_factor": uom_info["pack_factor"],
                "normalized_uom": uom_info["normalized_uom"],
                "normalized_qty": norm_qty,
                "unit_price": item.unit_price,
                "normalized_unit_price": norm_price,
                "line_total": item.line_total,
                "is_surcharge": item.is_surcharge,
                "surcharge_category": item.surcharge_category,
                "confidence": item.confidence,
                "bbox_json": item.bbox.model_dump() if item.bbox else {},
            }
        )

    for s_idx, sur in enumerate(extracted.surcharges, start=len(norm_lines_payload) + 1):
        norm_lines_payload.append(
            {
                "line_index": s_idx,
                "sku": f"SUR-{sur.category}",
                "description": sur.description,
                "quantity": Decimal("1"),
                "accepted_quantity": None,
                "rejected_quantity": None,
                "rejection_reason": None,
                "uom_raw": "CHARGE",
                "pack_factor": Decimal("1"),
                "normalized_uom": "CHARGE",
                "normalized_qty": Decimal("1"),
                "unit_price": sur.amount,
                "normalized_unit_price": sur.amount,
                "line_total": sur.amount,
                "is_surcharge": True,
                "surcharge_category": sur.category,
                "confidence": sur.confidence,
                "bbox_json": sur.bbox.model_dump() if sur.bbox else {},
            }
        )

    page_nums = [
        ln.bbox.page_number
        for ln in extracted.line_items
        if ln.bbox is not None
    ]
    page_count = max(page_nums) if page_nums else 1

    doc = Document(
        sha256_hash=sha256_hash,
        doc_type=extracted.doc_type,
        doc_number=extracted.doc_number,
        po_number_ref=extracted.po_number,
        vendor_id=vendor.id if vendor else None,
        vendor_name_raw=extracted.vendor_name,
        vendor_tax_id_raw=extracted.vendor_tax_id,
        vendor_bank_account_raw=extracted.vendor_bank_account,
        issue_date=extracted.issue_date,
        due_date=extracted.due_date,
        payment_terms=extracted.payment_terms,
        currency=extracted.currency,
        subtotal=extracted.subtotal,
        tax_amount=extracted.tax_amount,
        surcharge_total=surcharge_total,
        grand_total=extracted.grand_total,
        file_path=file_path,
        mime_type=mime_type,
        page_count=page_count,
        ingestion_channel=ingestion_channel,
        avg_confidence=avg_conf,
        extraction_payload=extracted.model_dump(mode="json"),
        line_item_hash=compute_line_item_hash(hash_tuples),
        scenario_tag=scenario_tag,
    )
    db.add(doc)
    db.flush()

    for lp in norm_lines_payload:
        db.add(DocumentLine(document_id=doc.id, **lp))
    db.flush()
    return doc


def extract_and_persist_document(
    db: Session,
    *,
    file_bytes: bytes,
    filename: str,
    mime_type: str | None = None,
    ingestion_channel: str = "UPLOAD",
    scenario_tag: str | None = None,
    existing_file_path: Path | None = None,
) -> tuple[Document, bool]:
    """Hash, extract, and persist a document without reconciling yet. Returns (doc, is_duplicate)."""
    t0 = time.perf_counter()
    sha = compute_sha256(file_bytes)

    existing = db.scalar(select(Document).where(Document.sha256_hash == sha))
    if existing:
        return existing, True

    if existing_file_path and existing_file_path.exists():
        stored_path = existing_file_path
    else:
        safe_name = f"{sha[:12]}_{Path(filename).name}"
        stored_path = settings.upload_dir / safe_name
        stored_path.write_bytes(file_bytes)

    guessed_mime = mime_type or mimetypes.guess_type(filename)[0] or "application/pdf"
    record_audit_event(
        db,
        step_name="DOCUMENT_INGESTED",
        message=f"Ingested {filename} via {ingestion_channel} (SHA-256 {sha[:12]}...).",
        document_sha256=sha,
        payload={"filename": filename, "channel": ingestion_channel},
    )

    extracted = extract_document(file_bytes, guessed_mime, sha, filename_hint=filename)
    doc = _persist_extracted_document(
        db,
        extracted=extracted,
        sha256_hash=sha,
        file_path=str(stored_path),
        mime_type=guessed_mime,
        ingestion_channel=ingestion_channel,
        scenario_tag=scenario_tag,
    )
    record_audit_event(
        db,
        step_name="IDP_EXTRACTED",
        message=(
            f"Extracted {doc.doc_type} {doc.doc_number} ({len(doc.lines)} lines, "
            f"avg conf {float(doc.avg_confidence):.1%})."
        ),
        document_id=doc.id,
        document_sha256=sha,
        duration_ms=int((time.perf_counter() - t0) * 1000),
    )
    db.commit()
    return doc, False


def _cases_for_document(db: Session, doc: Document) -> list[ReconciliationCase]:
    direct = db.scalars(
        select(ReconciliationCase).where(ReconciliationCase.invoice_document_id == doc.id)
    ).all()
    if direct:
        return list(direct)
    linked_ids = db.scalars(
        select(CaseLinkedDocument.case_id).where(CaseLinkedDocument.document_id == doc.id)
    ).all()
    if not linked_ids:
        return []
    return list(
        db.scalars(select(ReconciliationCase).where(ReconciliationCase.id.in_(linked_ids))).all()
    )


def ingest_bytes_and_reconcile(
    db: Session,
    *,
    file_bytes: bytes,
    filename: str,
    mime_type: str | None = None,
    ingestion_channel: str = "UPLOAD",
    scenario_tag: str | None = None,
    existing_file_path: Path | None = None,
) -> tuple[Document, list[ReconciliationCase]]:
    """Ingest raw file bytes (PDF/IMG/JSON), hash SHA-256, extract, persist, and run 3-way pipeline."""
    doc, _is_dup = extract_and_persist_document(
        db,
        file_bytes=file_bytes,
        filename=filename,
        mime_type=mime_type,
        ingestion_channel=ingestion_channel,
        scenario_tag=scenario_tag,
        existing_file_path=existing_file_path,
    )
    cases = trigger_reconciliation_for_document(db, doc, actor="BOT")
    return doc, cases


def ingest_batch_dependency_ordered(
    db: Session,
    files: list[dict[str, Any]],
    *,
    ingestion_channel: str = "UPLOAD",
) -> list[dict[str, Any]]:
    """Extract all uploaded files first, sort PO -> GRN -> INVOICE -> CREDIT_NOTE, then reconcile sequentially."""
    extracted_entries: list[dict[str, Any]] = []
    for item in files:
        doc, is_dup = extract_and_persist_document(
            db,
            file_bytes=item["bytes"],
            filename=item["filename"],
            mime_type=item.get("mime_type"),
            ingestion_channel=ingestion_channel,
        )
        extracted_entries.append(
            {
                "filename": item["filename"],
                "doc": doc,
                "duplicate": is_dup,
            }
        )

    extracted_entries.sort(
        key=lambda e: _DOC_DEPENDENCY_ORDER.get(e["doc"].doc_type, 99)
    )

    results: list[dict[str, Any]] = []
    for entry in extracted_entries:
        doc: Document = entry["doc"]
        cases = trigger_reconciliation_for_document(db, doc, actor="BOT")
        if not cases:
            cases = _cases_for_document(db, doc)
        results.append(
            {
                "filename": entry["filename"],
                "document_id": doc.id,
                "doc_type": doc.doc_type,
                "doc_number": doc.doc_number,
                "po_number": doc.po_number_ref,
                "vendor_name": doc.vendor_name_raw,
                "line_items_count": len([ln for ln in doc.lines if not ln.is_surcharge]),
                "avg_confidence": str(doc.avg_confidence),
                "sha256_hash": doc.sha256_hash,
                "duplicate": entry["duplicate"],
                "message": (
                    f"Duplicate file detected (already ingested as {doc.doc_number}); reopened existing record."
                    if entry["duplicate"]
                    else f"Extracted and processed {doc.doc_type} {doc.doc_number}."
                ),
                "cases": [
                    {
                        "id": c.id,
                        "case_number": c.case_number,
                        "status": c.status,
                    }
                    for c in cases
                ],
            }
        )
    return results


def ingest_erp_csv_or_json(db: Session, raw_text: str, content_type: str = "json") -> list[tuple[Document, list[ReconciliationCase]]]:
    """Ingest structured ERP JSON list or CSV records directly into the reconciliation pipeline."""
    records: list[dict[str, Any]]
    if content_type.lower() == "csv":
        reader = csv.DictReader(io.StringIO(raw_text))
        grouped: dict[str, dict[str, Any]] = {}
        for row in reader:
            dnum = row["doc_number"]
            if dnum not in grouped:
                grouped[dnum] = {
                    "doc_type": row["doc_type"],
                    "doc_number": dnum,
                    "po_number": row.get("po_number") or None,
                    "vendor_name": row["vendor_name"],
                    "vendor_tax_id": row.get("vendor_tax_id") or None,
                    "vendor_bank_account": row.get("vendor_bank_account") or None,
                    "issue_date": row.get("issue_date") or None,
                    "due_date": row.get("due_date") or None,
                    "payment_terms": row.get("payment_terms") or "Net 30",
                    "subtotal": row.get("subtotal", "0"),
                    "tax_amount": row.get("tax_amount", "0"),
                    "grand_total": row.get("grand_total", "0"),
                    "line_items": [],
                }
            grouped[dnum]["line_items"].append(
                {
                    "line_id": f"L{len(grouped[dnum]['line_items']) + 1}",
                    "sku": row.get("sku") or None,
                    "description": row["description"],
                    "quantity": row["quantity"],
                    "accepted_quantity": row.get("accepted_quantity") or None,
                    "rejected_quantity": row.get("rejected_quantity") or None,
                    "uom": row.get("uom", "UNIT"),
                    "unit_price": row.get("unit_price", "0"),
                    "line_total": row.get("line_total", "0"),
                }
            )
        records = list(grouped.values())
    else:
        parsed = json.loads(raw_text)
        records = parsed if isinstance(parsed, list) else [parsed]

    results: list[tuple[Document, list[ReconciliationCase]]] = []
    for rec in records:
        payload_bytes = json.dumps(rec, sort_keys=True).encode("utf-8")
        doc, cases = ingest_bytes_and_reconcile(
            db,
            file_bytes=payload_bytes,
            filename=f"{rec.get('doc_number', 'erp_doc')}.json",
            mime_type="application/json",
            ingestion_channel="ERP",
        )
        results.append((doc, cases))
    return results
