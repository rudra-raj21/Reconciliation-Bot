import base64
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Document
from app.db.session import get_db
from app.schemas.comms import EmailWebhookRequest
from app.services.ingestion import (
    ingest_batch_dependency_ordered,
    ingest_bytes_and_reconcile,
    ingest_erp_csv_or_json,
)


router = APIRouter(prefix="/api/v1", tags=["documents"])


def serialize_document(doc: Document) -> dict[str, Any]:
    return {
        "id": doc.id,
        "sha256_hash": doc.sha256_hash,
        "doc_type": doc.doc_type,
        "doc_number": doc.doc_number,
        "po_number_ref": doc.po_number_ref,
        "vendor_id": doc.vendor_id,
        "vendor_name_raw": doc.vendor_name_raw,
        "vendor_tax_id_raw": doc.vendor_tax_id_raw,
        "vendor_bank_account_raw": doc.vendor_bank_account_raw,
        "issue_date": doc.issue_date.isoformat() if doc.issue_date else None,
        "due_date": doc.due_date.isoformat() if doc.due_date else None,
        "payment_terms": doc.payment_terms,
        "currency": doc.currency,
        "subtotal": str(doc.subtotal),
        "tax_amount": str(doc.tax_amount),
        "surcharge_total": str(doc.surcharge_total),
        "grand_total": str(doc.grand_total),
        "mime_type": doc.mime_type,
        "page_count": doc.page_count,
        "ingestion_channel": doc.ingestion_channel,
        "avg_confidence": str(doc.avg_confidence),
        "file_url": f"/api/v1/documents/{doc.id}/file",
        "extraction_payload": doc.extraction_payload,
        "lines": [
            {
                "id": ln.id,
                "line_index": ln.line_index,
                "sku": ln.sku,
                "description": ln.description,
                "quantity": str(ln.quantity),
                "accepted_quantity": str(ln.accepted_quantity) if ln.accepted_quantity is not None else None,
                "rejected_quantity": str(ln.rejected_quantity) if ln.rejected_quantity is not None else None,
                "rejection_reason": ln.rejection_reason,
                "uom_raw": ln.uom_raw,
                "pack_factor": str(ln.pack_factor),
                "normalized_uom": ln.normalized_uom,
                "normalized_qty": str(ln.normalized_qty),
                "unit_price": str(ln.unit_price),
                "normalized_unit_price": str(ln.normalized_unit_price),
                "line_total": str(ln.line_total),
                "is_surcharge": ln.is_surcharge,
                "surcharge_category": ln.surcharge_category,
                "confidence": str(ln.confidence),
                "bbox": ln.bbox_json,
            }
            for ln in doc.lines
        ],
    }


@router.post("/documents/upload")
async def upload_documents(
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    file_items: list[dict[str, Any]] = []
    for f in files:
        raw = await f.read()
        if not raw:
            continue
        file_items.append(
            {
                "bytes": raw,
                "filename": f.filename or "upload.pdf",
                "mime_type": f.content_type,
            }
        )

    if not file_items:
        raise HTTPException(status_code=400, detail="No non-empty files provided.")

    try:
        results = ingest_batch_dependency_ordered(
            db,
            file_items,
            ingestion_channel="UPLOAD",
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {"uploaded": results}


@router.post("/ingest/email-webhook")
def ingest_email_webhook(
    payload: EmailWebhookRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ingested = []
    for att in payload.attachments:
        raw = base64.b64decode(att.content_base64)
        try:
            doc, cases = ingest_bytes_and_reconcile(
                db,
                file_bytes=raw,
                filename=att.filename,
                mime_type=att.mime_type,
                ingestion_channel="EMAIL",
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        ingested.append(
            {
                "document_id": doc.id,
                "doc_type": doc.doc_type,
                "doc_number": doc.doc_number,
                "cases": [{"id": c.id, "case_number": c.case_number, "status": c.status} for c in cases],
            }
        )
    return {"from_email": payload.from_email, "subject": payload.subject, "ingested": ingested}


@router.post("/ingest/erp-feed")
async def ingest_erp_feed(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    content_type = request.headers.get("content-type", "application/json")
    raw_text = (await request.body()).decode("utf-8")
    fmt = "csv" if "csv" in content_type.lower() else "json"
    try:
        items = ingest_erp_csv_or_json(db, raw_text, content_type=fmt)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"Invalid ERP feed payload: {exc}") from exc
    return {
        "ingested_count": len(items),
        "documents": [
            {
                "document_id": doc.id,
                "doc_type": doc.doc_type,
                "doc_number": doc.doc_number,
                "cases": [{"id": c.id, "case_number": c.case_number, "status": c.status} for c in cases],
            }
            for doc, cases in items
        ],
    }


@router.get("/documents")
def list_documents(
    doc_type: str | None = Query(default=None),
    include_seed: bool = Query(default=False),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(Document).order_by(Document.id.desc())
    if not include_seed:
        stmt = stmt.where(
            (Document.scenario_tag.is_(None))
            | (Document.scenario_tag != "scenario_4_seed")
        )
    if doc_type:
        stmt = stmt.where(Document.doc_type == doc_type.upper())
    docs = db.scalars(stmt).all()
    return {
        "documents": [
            {
                "id": d.id,
                "doc_type": d.doc_type,
                "doc_number": d.doc_number,
                "po_number_ref": d.po_number_ref,
                "vendor_name_raw": d.vendor_name_raw,
                "grand_total": str(d.grand_total),
                "issue_date": d.issue_date.isoformat() if d.issue_date else None,
            }
            for d in docs
        ]
    }


@router.get("/documents/{document_id}")
def get_document(document_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    doc = db.get(Document, document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return serialize_document(doc)


@router.get("/documents/{document_id}/file")
def get_document_file(document_id: int, db: Session = Depends(get_db)):
    doc = db.get(Document, document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    fpath = Path(doc.file_path)
    if not fpath.exists():
        raise HTTPException(status_code=404, detail="Document artifact file missing on disk")
    return FileResponse(path=str(fpath), media_type=doc.mime_type, filename=fpath.name)
