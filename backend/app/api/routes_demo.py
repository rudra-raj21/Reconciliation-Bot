import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    AuditEvent,
    CaseLinkedDocument,
    Document,
    DocumentLine,
    ErpGlEntry,
    InboxMessage,
    PoLineLedger,
    PoLineLedgerEntry,
    Policy,
    ProcessedEmail,
    ReconciliationCase,
    WarehouseMagicLink,
)
from app.db.seed import seed_database
from app.db.session import get_db
from app.services.erp_ledger import broadcast_roi_update
from app.services.ingestion import ingest_bytes_and_reconcile
from synthetic_gen.generator import generate_all_demo_artifacts


router = APIRouter(prefix="/api/v1/demo", tags=["demo"])


def _clear_non_seed_records(db: Session, scenario_tag: str | None = None, reset_policies: bool = False) -> None:
    """Safely purge demo/uploaded records in FK-safe order while preserving seed baseline INV-8841."""
    if scenario_tag:
        case_ids = db.scalars(
            select(ReconciliationCase.id).where(ReconciliationCase.scenario_tag == scenario_tag)
        ).all()
        doc_ids = db.scalars(
            select(Document.id).where(Document.scenario_tag == scenario_tag)
        ).all()
    else:
        case_ids = db.scalars(
            select(ReconciliationCase.id).where(
                (ReconciliationCase.scenario_tag.is_(None))
                | (ReconciliationCase.scenario_tag != "scenario_4_seed")
            )
        ).all()
        doc_ids = db.scalars(
            select(Document.id).where(
                (Document.scenario_tag.is_(None))
                | (Document.scenario_tag != "scenario_4_seed")
            )
        ).all()

    if case_ids:
        db.execute(delete(WarehouseMagicLink).where(WarehouseMagicLink.case_id.in_(case_ids)))
        db.execute(delete(ErpGlEntry).where(ErpGlEntry.case_id.in_(case_ids)))
        db.execute(delete(InboxMessage).where(InboxMessage.case_id.in_(case_ids)))
        db.execute(delete(AuditEvent).where(AuditEvent.case_id.in_(case_ids)))
        db.execute(delete(CaseLinkedDocument).where(CaseLinkedDocument.case_id.in_(case_ids)))
        db.execute(delete(ReconciliationCase).where(ReconciliationCase.id.in_(case_ids)))

    if doc_ids:
        db.execute(delete(AuditEvent).where(AuditEvent.document_id.in_(doc_ids)))
        db.execute(delete(PoLineLedgerEntry).where(PoLineLedgerEntry.document_id.in_(doc_ids)))
        po_line_ids = db.scalars(select(DocumentLine.id).where(DocumentLine.document_id.in_(doc_ids))).all()
        if po_line_ids:
            db.execute(delete(PoLineLedgerEntry).where(PoLineLedgerEntry.po_line_id.in_(po_line_ids)))
            db.execute(delete(PoLineLedger).where(PoLineLedger.po_line_id.in_(po_line_ids)))
        db.execute(delete(DocumentLine).where(DocumentLine.document_id.in_(doc_ids)))
        db.execute(delete(Document).where(Document.id.in_(doc_ids)))

    if not scenario_tag:
        db.execute(delete(ProcessedEmail).where(ProcessedEmail.message_id.like("sim-%")))
        db.execute(delete(AuditEvent).where(AuditEvent.case_id.is_(None), AuditEvent.document_id.is_(None)))

    if reset_policies:
        db.execute(delete(Policy).where(Policy.created_by != "system"))

    db.commit()


def _ensure_manifest() -> list[dict[str, Any]]:
    manifest_path = settings.generated_dir / "demo_manifest.json"
    if not manifest_path.exists():
        generate_all_demo_artifacts()
    return json.loads(manifest_path.read_text(encoding="utf-8"))


def _run_scenario_entries(db: Session, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    last_cases = []
    for entry in entries:
        fpath = Path(entry["file_path"])
        if not fpath.exists():
            generate_all_demo_artifacts()
        _, cases = ingest_bytes_and_reconcile(
            db,
            file_bytes=fpath.read_bytes(),
            filename=fpath.name,
            mime_type=entry["mime_type"],
            ingestion_channel="DEMO",
            scenario_tag=entry["scenario_tag"],
            existing_file_path=fpath,
        )
        if cases:
            last_cases = cases

    return [
        {
            "case_id": c.id,
            "case_number": c.case_number,
            "status": c.status,
            "scenario_tag": c.scenario_tag,
            "net_payable_amount": str(c.net_payable_amount),
        }
        for c in last_cases
    ]


@router.post("/reset")
def reset_demo(
    reset_policies: bool = Query(default=True),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _clear_non_seed_records(db, scenario_tag=None, reset_policies=reset_policies)
    seed_database(db)
    roi = broadcast_roi_update(db)
    return {"status": "reset", "roi": roi}


@router.post("/run-batch")
def run_demo_batch(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Pitch-safe batch runner: cleans prior demo cases idempotently and executes Scenarios 1-5."""
    _clear_non_seed_records(db, scenario_tag=None, reset_policies=False)
    seed_database(db)
    manifest = _ensure_manifest()

    by_scenario: dict[str, list[dict[str, Any]]] = {}
    for entry in manifest:
        by_scenario.setdefault(str(entry["scenario_id"]), []).append(entry)

    results: dict[str, Any] = {}
    for sc_id in ["1", "2", "3", "4", "5"]:
        results[f"scenario_{sc_id}"] = _run_scenario_entries(db, by_scenario.get(sc_id, []))

    roi = broadcast_roi_update(db)
    return {"scenarios": results, "roi": roi}


@router.post("/run/{scenario_id}")
def run_single_scenario(scenario_id: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    if scenario_id not in {"1", "2", "3", "4", "5"}:
        raise HTTPException(status_code=404, detail="Scenario must be 1..5")
    seed_database(db)
    tag = f"scenario_{scenario_id}"
    _clear_non_seed_records(db, scenario_tag=tag, reset_policies=False)
    manifest = _ensure_manifest()
    entries = [e for e in manifest if str(e["scenario_id"]) == scenario_id]
    cases = _run_scenario_entries(db, entries)
    roi = broadcast_roi_update(db)
    return {"scenario_id": scenario_id, "cases": cases, "roi": roi}
