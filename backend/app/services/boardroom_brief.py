import base64
import csv
import hashlib
import io
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image, ImageDraw
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import (
    AuditEvent,
    CaseLinkedDocument,
    Document,
    DocumentLine,
    InboxMessage,
    Policy,
    ReconciliationCase,
    Vendor,
)
from app.services.reconciliation_engine import compute_early_payment_metrics


_SEVERITY_WEIGHTS: dict[str, Decimal] = {
    "CRITICAL": Decimal("10000"),
    "HIGH": Decimal("5000"),
    "MEDIUM": Decimal("1000"),
    "LOW": Decimal("200"),
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _q2(val: Decimal) -> Decimal:
    return val.quantize(Decimal("0.01"))


def _fmt_money(val: Decimal | str) -> str:
    d = Decimal(str(val or "0")).quantize(Decimal("0.01"))
    return f"${d:,.2f}"


def _crop_visual_evidence_png(
    doc: Document | None,
    bbox: dict[str, Any] | None,
    severity: str,
) -> bytes | None:
    """Crop normalized [ymin, xmin, ymax, xmax] evidence region with ~18px padding and highlight border."""
    if not doc or not doc.file_path:
        return None
    fpath = Path(doc.file_path)
    if not fpath.exists():
        return None

    # Default highlight band near upper header if bbox missing
    if not bbox or "ymin" not in bbox:
        ymin, xmin, ymax, xmax = 0.08, 0.05, 0.38, 0.95
        page_num = 1
    else:
        ymin = max(0.0, min(0.95, float(bbox.get("ymin", 0.1))))
        xmin = max(0.0, min(0.95, float(bbox.get("xmin", 0.05))))
        ymax = max(ymin + 0.02, min(1.0, float(bbox.get("ymax", ymin + 0.06))))
        xmax = max(xmin + 0.05, min(1.0, float(bbox.get("xmax", 0.95))))
        page_num = int(bbox.get("page_number") or 1)

    border_color = (225, 29, 72) if severity in ("CRITICAL", "HIGH") else (217, 119, 6)

    try:
        is_pdf = doc.mime_type == "application/pdf" or fpath.suffix.lower() == ".pdf"
        if is_pdf:
            with pymupdf.open(str(fpath)) as pdf:
                if len(pdf) == 0:
                    return None
                p_idx = max(0, min(len(pdf) - 1, page_num - 1))
                page = pdf[p_idx]
                pix = page.get_pixmap(matrix=pymupdf.Matrix(2.0, 2.0), alpha=False)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        else:
            img = Image.open(str(fpath)).convert("RGB")

        w, h = img.size
        # Include enough horizontal context (e.g. label to right of value or row start) + 18px vertical padding
        ctx_xmin = min(xmin, max(0.03, xmin - 0.18))
        ctx_xmax = max(xmax, min(0.97, xmax + 0.18))
        box_x0 = int(ctx_xmin * w)
        box_y0 = int(ymin * h)
        box_x1 = int(ctx_xmax * w)
        box_y1 = int(ymax * h)

        pad_x = 24
        pad_y = 22
        crop_x0 = max(0, box_x0 - pad_x)
        crop_y0 = max(0, box_y0 - pad_y)
        crop_x1 = min(w, box_x1 + pad_x)
        crop_y1 = min(h, box_y1 + pad_y)

        # Guarantee minimum readable snippet dimensions
        if crop_x1 - crop_x0 < 240:
            extra = (240 - (crop_x1 - crop_x0)) // 2
            crop_x0 = max(0, crop_x0 - extra)
            crop_x1 = min(w, crop_x1 + extra)
        if crop_y1 - crop_y0 < 90:
            extra = (90 - (crop_y1 - crop_y0)) // 2
            crop_y0 = max(0, crop_y0 - extra)
            crop_y1 = min(h, crop_y1 + extra)

        cropped = img.crop((crop_x0, crop_y0, crop_x1, crop_y1))
        draw = ImageDraw.Draw(cropped)

        # Draw subtle highlight around exact target normalized box inside the crop
        hx0 = max(2, int(xmin * w) - crop_x0 - 4)
        hy0 = max(2, int(ymin * h) - crop_y0 - 4)
        hx1 = min(cropped.width - 3, int(xmax * w) - crop_x0 + 4)
        hy1 = min(cropped.height - 3, int(ymax * h) - crop_y0 + 4)
        if hx1 > hx0 + 4 and hy1 > hy0 + 4:
            draw.rectangle([hx0, hy0, hx1, hy1], outline=border_color, width=3)

        out_buf = io.BytesIO()
        cropped.save(out_buf, format="PNG")
        return out_buf.getvalue()
    except Exception:
        return None


def _recommended_action_for_case(case: ReconciliationCase, primary_disc: dict[str, Any] | None) -> str:
    code = (primary_disc or {}).get("code", "")
    if code == "BEC_BANK_MISMATCH":
        return "HOLD PAYMENT IMMEDIATELY — Verify remittance bank change via known phone callback to CFO/Controller."
    if code == "NEAR_DUPLICATE_INVOICE":
        return "REJECT DUPLICATE — Confirm prior settlement journal before releasing any funds."
    if code in ("QTY_OVERBILL", "DAMAGED_GOODS_BILLED"):
        return "REQUIRE CREDIT NOTE — Hold overbilled delta and follow up in /inbox Resolution Center."
    if code == "MISSING_GRN":
        return "DISPATCH WAREHOUSE MAGIC LINK — Obtain dock receipt confirmation before approving."
    if code == "MISSING_PO":
        return "LINK PURCHASE ORDER — Attach missing PO in Split-Screen Evidence Inspector."
    if code == "VENDOR_DISPUTED_CLAIM":
        return "ESCALATE TO PROCUREMENT — Vendor rejected dispute claim; controller arbitration required."
    if code in ("UNPLANNED_SURCHARGE", "POLICY_VIOLATION", "PRICE_VARIANCE"):
        return "REVIEW POLICY EXCEPTION — Approve override, update NL Policy rule, or request vendor Credit Note."
    return "REVIEW & RESOLVE — Inspect 3-way match evidence prior to ERP GL posting."


def _build_citations_for_discrepancy(
    db: Session,
    *,
    case: ReconciliationCase,
    case_idx_url_idx: int,
    disc: dict[str, Any] | None,
    inv: Document,
    po: Document | None,
    grns: list[Document],
    vendor: Vendor | None,
    events: list[AuditEvent],
    policies_by_id: dict[int, Policy],
    include_visual_crop: bool = True,
) -> dict[str, Any]:
    d = disc or {}
    code = str(d.get("code") or case.status)
    severity = str(d.get("severity") or ("HIGH" if case.status == "QUARANTINED" else "MEDIUM"))
    impact = Decimal(str(d.get("financial_impact") or "0")).quantize(Decimal("0.01"))
    if impact <= Decimal("0"):
        impact = max(case.overbill_prevented_amount, case.fraud_prevented_amount, case.variance_amount, Decimal("0.00")).quantize(Decimal("0.01"))

    inv_bbox = d.get("invoice_bbox") or d.get("po_bbox") or d.get("grn_bbox")
    source_doc: Document = inv
    if d.get("invoice_document_id"):
        source_doc = db.get(Document, int(d["invoice_document_id"])) or inv
    elif not d.get("invoice_bbox") and d.get("po_document_id") and d.get("po_bbox"):
        source_doc = db.get(Document, int(d["po_document_id"])) or inv
    elif not d.get("invoice_bbox") and d.get("grn_document_id") and d.get("grn_bbox"):
        source_doc = db.get(Document, int(d["grn_document_id"])) or inv

    page_num = int((inv_bbox or {}).get("page_number") or 1)

    # 1. Line or Clause Citation
    meta = d.get("metadata") or {}
    matched_line: DocumentLine | None = None
    if inv_bbox and inv.lines:
        for ln in inv.lines:
            if ln.bbox_json == inv_bbox:
                matched_line = ln
                break

    if code == "BEC_BANK_MISMATCH":
        line_or_clause = f"{inv.doc_number} · Page {page_num}, Remittance Bank Clause ({inv.vendor_bank_account_raw or 'Unverified'})"
    elif code == "NEAR_DUPLICATE_INVOICE":
        line_or_clause = f"{inv.doc_number} · Page {page_num}, Composite Line-Item Signature (sha256:{inv.line_item_hash[:12]})"
    elif matched_line is not None:
        sku_label = f"SKU: {matched_line.sku}" if matched_line.sku else matched_line.description[:28]
        line_or_clause = f"{inv.doc_number} · Page {page_num}, Line {matched_line.line_index} ({sku_label})"
    elif code == "MISSING_GRN":
        line_or_clause = f"{po.doc_number if po else inv.po_number_ref or 'PO'} / {inv.doc_number} · Page {page_num}, Receiving Reference"
    elif code == "MISSING_PO":
        line_or_clause = f"{inv.doc_number} · Page {page_num}, PO Reference Header ({inv.po_number_ref or 'None'})"
    elif case.line_alignments_json:
        al0 = case.line_alignments_json[0]
        line_or_clause = f"{inv.doc_number} · Page {page_num}, Line 1 (SKU: {al0.get('sku') or 'N/A'})"
    else:
        line_or_clause = f"{inv.doc_number} · Page {page_num}, Header Total Clause"

    # 2. Metric Proof (Exact 3-Way Numbers)
    matching_al = None
    if matched_line:
        matching_al = next((a for a in (case.line_alignments_json or []) if a.get("inv_line_id") == matched_line.id), None)
    if not matching_al and meta.get("po_line_id"):
        matching_al = next((a for a in (case.line_alignments_json or []) if a.get("po_line_id") == meta.get("po_line_id")), None)
    if not matching_al and case.line_alignments_json:
        matching_al = case.line_alignments_json[0]

    if code == "BEC_BANK_MISMATCH":
        master_acct = vendor.bank_account_number if vendor else "UNKNOWN"
        metric_proof = (
            f"Invoice Bank: {inv.vendor_bank_account_raw or 'N/A'} != Vendor Master: {master_acct} "
            f"-> Fraud Exposure: {_fmt_money(inv.grand_total)}"
        )
    elif code == "NEAR_DUPLICATE_INVOICE":
        metric_proof = (
            f"Line-Item Hash Collision (sha256:{inv.line_item_hash[:12]}) against Historical Paid Invoice "
            f"-> Duplicate Exposure: {_fmt_money(inv.grand_total)}"
        )
    elif code == "UNPLANNED_SURCHARGE" or (code == "POLICY_VIOLATION" and meta.get("category")):
        cat = str(meta.get("category") or "SURCHARGE")
        metric_proof = (
            f"PO Allowed Surcharge: $0.00 | Invoice {cat}: {_fmt_money(impact)} "
            f"(Grand Total: {_fmt_money(inv.grand_total)})"
        )
    elif matching_al and code in ("QTY_OVERBILL", "DAMAGED_GOODS_BILLED", "PRICE_VARIANCE"):
        ord_q = Decimal(str(matching_al.get("ordered_qty", "0"))).quantize(Decimal("1"))
        acc_q = Decimal(str(matching_al.get("accepted_qty", "0"))).quantize(Decimal("1"))
        rej_q = Decimal(str(matching_al.get("rejected_qty", "0"))).quantize(Decimal("1"))
        bill_q = Decimal(str(matching_al.get("billed_qty", "0"))).quantize(Decimal("1"))
        po_p = _fmt_money(matching_al.get("po_unit_price", "0"))
        inv_p = _fmt_money(matching_al.get("inv_unit_price", "0"))
        metric_proof = (
            f"PO Ordered: {ord_q} @ {po_p} | GRN Accepted: {acc_q} ({rej_q} Rej) | "
            f"Net Billed: {bill_q} @ {inv_p} -> Variance: +{_fmt_money(impact)}"
        )
    else:
        metric_proof = (
            f"Invoice Billed: {_fmt_money(case.original_billed_total)} | Linked GRNs: {len(grns)} "
            f"| Quantified Exposure: {_fmt_money(impact)}"
        )

    # 3. Policy Citation
    policy_citation = "Policy Engine Standard Guardrail"
    if meta.get("policy_id") and int(meta["policy_id"]) in policies_by_id:
        pol = policies_by_id[int(meta["policy_id"])]
        policy_citation = f"Policy #{pol.id} [{pol.name}]: {pol.natural_language_rule}"
    elif code == "BEC_BANK_MISMATCH":
        policy_citation = "Policy #0 [BEC Bank Account Shield]: invoice.bank_account != vendor_master.bank_account -> QUARANTINE"
    elif code == "NEAR_DUPLICATE_INVOICE":
        policy_citation = "Policy #0 [Duplicate Signature Shield]: duplicate line_item_hash within active AP window -> QUARANTINE"
    elif code in ("QTY_OVERBILL", "DAMAGED_GOODS_BILLED"):
        policy_citation = "Policy #0 [3-Way Ledger Quantity Rule]: effective_billed_qty <= cumulative_accepted_qty"
    elif code == "MISSING_GRN":
        policy_citation = "Policy #0 [3-Way Receipt Requirement]: verified warehouse GRN required prior to GL release"
    elif code == "MISSING_PO":
        policy_citation = "Policy #0 [PO Linking Requirement]: matched Purchase Order required prior to payment"
    elif case.applied_policy_ids:
        pid = int(case.applied_policy_ids[0])
        if pid in policies_by_id:
            pol = policies_by_id[pid]
            policy_citation = f"Policy #{pol.id} [{pol.name}]: {pol.natural_language_rule}"

    # 4. Audit Log Citation
    preferred_steps = ("FRAUD_SHIELD_BLOCK", "DISPUTE_DISPATCHED", "CASE_QUARANTINED", "AWAITING_GRN", "LINK_MISSING_PO", "DISPUTE_REJECTED_ESCALATED")
    chosen_ev = next((e for e in reversed(events) if e.step_name in preferred_steps), events[-1] if events else None)
    if chosen_ev:
        sha_short = (chosen_ev.document_sha256 or inv.sha256_hash)[:16]
        ts_str = _ensure_utc(chosen_ev.created_at).strftime("%Y-%m-%dT%H:%M:%SZ")
        audit_log_citation = f"AuditEvent #{chosen_ev.id} [{chosen_ev.step_name}] · {ts_str} · sha256:{sha_short}"
    else:
        audit_log_citation = f"Document {inv.doc_number} · sha256:{inv.sha256_hash[:16]}"

    # 5. Deep Link
    deep_link = f"{settings.app_public_url.rstrip('/')}/cases/{case.id}?discrepancy={case_idx_url_idx}"

    # 6. Cropped Visual Evidence PNG
    crop_bytes = _crop_visual_evidence_png(source_doc, inv_bbox, severity) if include_visual_crop else None
    crop_data_url = (
        f"data:image/png;base64,{base64.b64encode(crop_bytes).decode('ascii')}"
        if crop_bytes
        else None
    )

    return {
        "discrepancy_code": code,
        "discrepancy_title": str(d.get("title") or case.root_cause_summary or code),
        "severity": severity,
        "financial_impact": str(impact),
        "line_or_clause_citation": line_or_clause,
        "metric_proof": metric_proof,
        "policy_citation": policy_citation,
        "audit_log_citation": audit_log_citation,
        "document_sha256": source_doc.sha256_hash,
        "deep_link_url": deep_link,
        "visual_crop_png_bytes": crop_bytes,
        "visual_crop_data_url": crop_data_url,
    }


def build_boardroom_brief(db: Session) -> dict[str, Any]:
    """Compile run-wide executive metrics, Top 3 Urgent Exceptions, verifiable citations, and full ledger."""
    now = _utcnow()
    today = now.date()

    docs = db.scalars(
        select(Document).where(
            (Document.scenario_tag.is_(None))
            | (Document.scenario_tag != "scenario_4_seed")
        )
    ).all()
    cases = db.scalars(
        select(ReconciliationCase)
        .where(
            (ReconciliationCase.scenario_tag.is_(None))
            | (ReconciliationCase.scenario_tag != "scenario_4_seed")
        )
        .order_by(ReconciliationCase.id.asc())
    ).all()
    policies = db.scalars(select(Policy)).all()
    policies_by_id = {p.id: p for p in policies}

    latest_audit_id = db.scalar(select(AuditEvent.id).order_by(AuditEvent.id.desc()).limit(1)) or 0

    docs_by_type = {"PO": 0, "GRN": 0, "INVOICE": 0, "CREDIT_NOTE": 0}
    for d in docs:
        docs_by_type[d.doc_type] = docs_by_type.get(d.doc_type, 0) + 1

    auto_approved_count = sum(1 for c in cases if c.status == "AUTO_APPROVED")
    quarantined_count = sum(1 for c in cases if c.status == "QUARANTINED")
    investigating_count = sum(1 for c in cases if c.status == "INVESTIGATING")
    disputed_count = sum(1 for c in cases if c.status == "DISPUTED")
    rejected_count = sum(1 for c in cases if c.status == "REJECTED")
    total_cases = len(cases)
    touchless_rate = (
        ((Decimal(auto_approved_count) / Decimal(total_cases)) * Decimal("100")).quantize(Decimal("0.1"))
        if total_cases > 0
        else Decimal("0.0")
    )

    total_billed = _q2(sum((c.original_billed_total for c in cases), Decimal("0.00")))
    total_net_payable = _q2(sum((c.net_payable_amount for c in cases), Decimal("0.00")))
    overbilling_prevented = _q2(sum((c.overbill_prevented_amount for c in cases), Decimal("0.00")))
    fraud_prevented = _q2(sum((c.fraud_prevented_amount for c in cases), Decimal("0.00")))
    total_risk_exposure = _q2(
        sum(
            (c.original_billed_total for c in cases if c.status in ("QUARANTINED", "DISPUTED", "REJECTED")),
            Decimal("0.00"),
        )
    )
    discounts_captured = _q2(
        sum((c.discount_eligible_amount for c in cases if c.status == "AUTO_APPROVED"), Decimal("0.00"))
    )

    # Calculate early discounts currently at risk on held/paused cases (2/10 Net 30 etc.)
    discounts_at_risk = Decimal("0.00")
    case_records: list[dict[str, Any]] = []
    held_candidates: list[dict[str, Any]] = []

    for c in cases:
        inv = db.get(Document, c.invoice_document_id)
        if not inv:
            continue
        po = db.get(Document, c.po_document_id) if c.po_document_id else None
        vendor = db.get(Vendor, c.vendor_id) if c.vendor_id else None
        vendor_name = vendor.name if vendor else inv.vendor_name_raw
        vendor_tier = vendor.tier if vendor else "STANDARD"

        links = db.scalars(select(CaseLinkedDocument).where(CaseLinkedDocument.case_id == c.id)).all()
        grns: list[Document] = []
        for lk in links:
            if lk.role == "GRN":
                gdoc = db.get(Document, lk.document_id)
                if gdoc:
                    grns.append(gdoc)

        events = list(
            db.scalars(
                select(AuditEvent).where(AuditEvent.case_id == c.id).order_by(AuditEvent.id.asc())
            ).all()
        )
        inbox_msgs = list(
            db.scalars(
                select(InboxMessage).where(InboxMessage.case_id == c.id).order_by(InboxMessage.id.asc())
            ).all()
        )

        # Compute potential early discount if held
        is_held = c.status in ("QUARANTINED", "DISPUTED", "INVESTIGATING", "REJECTED")
        pot_disc, pot_deadline, _ = compute_early_payment_metrics(
            inv.payment_terms or (po.payment_terms if po else None),
            inv.issue_date,
            c.original_billed_total,
        )
        if is_held and pot_disc > Decimal("0") and c.status != "REJECTED":
            discounts_at_risk += pot_disc

        # Determine deadline bonus for urgency ranking
        deadline_bonus = Decimal("0")
        if is_held and pot_deadline and (pot_deadline - today).days <= 2:
            deadline_bonus = Decimal("1500")
        elif any(
            m.direction == "OUTBOUND"
            and (m.escalation_count > 0 or (m.sla_due_at and _ensure_utc(m.sla_due_at) <= now))
            for m in inbox_msgs
        ):
            deadline_bonus = Decimal("1500")

        discs = c.discrepancies_json or []
        best_disc: dict[str, Any] | None = None
        best_disc_idx = 0
        best_weight = Decimal("-1")
        for idx, d in enumerate(discs):
            w = _SEVERITY_WEIGHTS.get(str(d.get("severity", "LOW")), Decimal("200"))
            imp = Decimal(str(d.get("financial_impact") or "0"))
            if w + imp > best_weight:
                best_weight = w + imp
                best_disc = d
                best_disc_idx = idx

        quantified_impact = max(
            Decimal(str((best_disc or {}).get("financial_impact") or "0")),
            c.overbill_prevented_amount,
            c.fraud_prevented_amount,
            c.variance_amount,
        ).quantize(Decimal("0.01"))

        if is_held:
            sev = str((best_disc or {}).get("severity") or ("HIGH" if c.status == "QUARANTINED" else "MEDIUM"))
            sev_w = _SEVERITY_WEIGHTS.get(sev, Decimal("1000"))
            urgency_score = (sev_w + quantified_impact + deadline_bonus).quantize(Decimal("0.01"))

            citation_bundle = _build_citations_for_discrepancy(
                db,
                case=c,
                case_idx_url_idx=best_disc_idx,
                disc=best_disc,
                inv=inv,
                po=po,
                grns=grns,
                vendor=vendor,
                events=events,
                policies_by_id=policies_by_id,
                include_visual_crop=True,
            )

            held_candidates.append(
                {
                    "case_id": c.id,
                    "case_number": c.case_number,
                    "status": c.status,
                    "vendor_name": vendor_name,
                    "vendor_tier": vendor_tier,
                    "invoice_number": inv.doc_number,
                    "po_number": po.doc_number if po else (inv.po_number_ref or "Unlinked"),
                    "grn_numbers": [g.doc_number for g in grns],
                    "billed_total": str(_q2(c.original_billed_total)),
                    "net_payable": str(_q2(c.net_payable_amount)),
                    "financial_impact": str(quantified_impact),
                    "severity": sev,
                    "urgency_score": str(urgency_score),
                    "urgency_num": urgency_score,
                    "impact_num": quantified_impact,
                    "deadline_bonus_applied": deadline_bonus > Decimal("0"),
                    "title": str((best_disc or {}).get("title") or c.root_cause_summary or c.status),
                    "explanation": str((best_disc or {}).get("explanation") or c.root_cause_summary),
                    "recommended_action": _recommended_action_for_case(c, best_disc),
                    "citations": citation_bundle,
                }
            )

        # Build citation rows for CSV across all cases / discrepancies
        disc_list_for_csv = list(enumerate(discs)) if discs else [(0, None)]
        for csv_idx, csv_disc in disc_list_for_csv:
            cit = _build_citations_for_discrepancy(
                db,
                case=c,
                case_idx_url_idx=csv_idx,
                disc=csv_disc,
                inv=inv,
                po=po,
                grns=grns,
                vendor=vendor,
                events=events,
                policies_by_id=policies_by_id,
                include_visual_crop=False,
            )
            case_records.append(
                {
                    "case_id": c.id,
                    "case_number": c.case_number,
                    "status": c.status,
                    "vendor_name": vendor_name,
                    "vendor_tier": vendor_tier,
                    "invoice_number": inv.doc_number,
                    "po_number": po.doc_number if po else (inv.po_number_ref or "Unlinked"),
                    "grn_numbers": ", ".join(g.doc_number for g in grns) if grns else "None",
                    "billed_total": str(_q2(c.original_billed_total)),
                    "net_payable": str(_q2(c.net_payable_amount)),
                    "quantified_risk_impact": cit["financial_impact"] if is_held else "0.00",
                    "discrepancy_type": cit["discrepancy_code"] if is_held else "NONE",
                    "severity": cit["severity"] if is_held else "PASS",
                    "line_or_clause_citation": cit["line_or_clause_citation"],
                    "metric_proof": cit["metric_proof"] if is_held else f"Matched 3-Way Total {_fmt_money(c.net_payable_amount)}",
                    "policy_citation": cit["policy_citation"] if is_held else "All Active Policies Passed",
                    "audit_log_citation": cit["audit_log_citation"],
                    "document_sha256": inv.sha256_hash,
                    "deep_link": cit["deep_link_url"],
                }
            )

    held_candidates.sort(
        key=lambda item: (item["urgency_num"], item["impact_num"], -item["case_id"]),
        reverse=True,
    )
    top_3_urgent = held_candidates[:3]
    rank_by_case_id = {item["case_id"]: rank for rank, item in enumerate(top_3_urgent, start=1)}

    for idx, item in enumerate(top_3_urgent, start=1):
        item["urgency_rank"] = idx
        item.pop("urgency_num", None)
        item.pop("impact_num", None)

    for row in case_records:
        r = rank_by_case_id.get(row["case_id"])
        row["urgency_rank"] = str(r) if r else ""

    # Run Integrity SHA-256 over sorted document hashes, cases, and latest audit event ID
    doc_digest_parts = sorted(
        [(d.sha256_hash, d.doc_type, d.doc_number) for d in docs]
    )
    case_digest_parts = sorted(
        [(c.case_number, c.status, str(_q2(c.net_payable_amount))) for c in cases]
    )
    integrity_payload = json.dumps(
        {
            "docs": doc_digest_parts,
            "cases": case_digest_parts,
            "latest_audit_id": latest_audit_id,
        },
        separators=(",", ":"),
    )
    run_integrity_sha256 = hashlib.sha256(integrity_payload.encode("utf-8")).hexdigest()

    metrics = {
        "total_documents_ingested": len(docs),
        "documents_by_type": docs_by_type,
        "total_cases_processed": total_cases,
        "auto_approved_count": auto_approved_count,
        "quarantined_count": quarantined_count,
        "investigating_count": investigating_count,
        "disputed_count": disputed_count,
        "rejected_count": rejected_count,
        "touchless_rate_pct": float(touchless_rate),
        "total_billed_value_dec": str(total_billed),
        "total_net_payable_dec": str(total_net_payable),
        "overbilling_prevented_dec": str(overbilling_prevented),
        "fraud_prevented_dec": str(fraud_prevented),
        "total_risk_exposure_dec": str(total_risk_exposure),
        "early_discounts_captured_dec": str(discounts_captured),
        "early_discounts_at_risk_dec": str(_q2(discounts_at_risk)),
        "run_integrity_sha256": run_integrity_sha256,
        "generated_at_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

    brief = {
        "metrics": metrics,
        "top_3_urgent_exceptions": top_3_urgent,
        "case_rows": case_records,
    }
    brief["markdown"] = render_brief_markdown(brief)
    return brief


def serialize_brief_json(brief: dict[str, Any]) -> dict[str, Any]:
    """Return JSON-safe brief structure (strips raw binary PNG bytes, retains base64 data URL)."""
    cleaned_top3: list[dict[str, Any]] = []
    for item in brief["top_3_urgent_exceptions"]:
        copy_item = {**item}
        cits = {**item["citations"]}
        cits.pop("visual_crop_png_bytes", None)
        copy_item["citations"] = cits
        cleaned_top3.append(copy_item)
    return {
        "metrics": brief["metrics"],
        "top_3_urgent_exceptions": cleaned_top3,
        "case_rows": brief["case_rows"],
        "markdown": brief["markdown"],
    }


def render_brief_markdown(brief: dict[str, Any]) -> str:
    m = brief["metrics"]
    dbt = m["documents_by_type"]
    lines: list[str] = [
        "# VeriLedger AP Executive Boardroom Brief",
        f"**Generated (UTC):** `{m['generated_at_utc']}`  ",
        f"**Run Integrity Seal (SHA-256):** `{m['run_integrity_sha256']}`",
        "",
        "## Executive Summary",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Documents Ingested | {m['total_documents_ingested']} (PO: {dbt.get('PO', 0)}, GRN: {dbt.get('GRN', 0)}, Invoice: {dbt.get('INVOICE', 0)}, Credit Note: {dbt.get('CREDIT_NOTE', 0)}) |",
        f"| Cases Processed | {m['total_cases_processed']} ({m['auto_approved_count']} Auto-Approved, {m['quarantined_count']} Quarantined, {m['disputed_count']} Disputed, {m['investigating_count']} Investigating) |",
        f"| Touchless Straight-Through Rate | {m['touchless_rate_pct']}% |",
        f"| Total Billed Value | {_fmt_money(m['total_billed_value_dec'])} |",
        f"| Net Approved Payable | {_fmt_money(m['total_net_payable_dec'])} |",
        f"| Overbilling Prevented | {_fmt_money(m['overbilling_prevented_dec'])} |",
        f"| Fraud Prevented (BEC / Duplicate) | {_fmt_money(m['fraud_prevented_dec'])} |",
        f"| Total Active Risk Exposure | {_fmt_money(m['total_risk_exposure_dec'])} |",
        f"| Early-Payment Discounts Captured | {_fmt_money(m['early_discounts_captured_dec'])} |",
        f"| Early-Payment Discounts At Risk | {_fmt_money(m['early_discounts_at_risk_dec'])} |",
        "",
        "## Top 3 Urgent Exceptions",
    ]

    top3 = brief["top_3_urgent_exceptions"]
    if not top3:
        lines.append("_All active invoices cleared cleanly with zero pending exceptions._")
    else:
        for item in top3:
            c = item["citations"]
            lines.extend(
                [
                    f"### #{item['urgency_rank']}. {item['case_number']} — {item['vendor_name']} [`{item['severity']}`]",
                    f"- **Status:** `{item['status']}` | **Quantified Impact:** `{_fmt_money(item['financial_impact'])}` | **Urgency Score:** `{item['urgency_score']}`",
                    f"- **Recommended Action:** {item['recommended_action']}",
                    f"- **Line / Clause Citation:** `{c['line_or_clause_citation']}`",
                    f"- **Metric Proof:** `{c['metric_proof']}`",
                    f"- **Policy Rule Citation:** `{c['policy_citation']}`",
                    f"- **Audit Log Proof:** `{c['audit_log_citation']}`",
                    f"- **Inspect Evidence:** [Open Visual Evidence Inspector]({c['deep_link_url']})",
                    "",
                ]
            )

    lines.extend(
        [
            "## Complete Run Ledger",
            "| Case # | Vendor | Status | PO # | Invoice # | Billed | Net Payable | Risk Impact |",
            "| --- | --- | --- | --- | --- | ---: | ---: | ---: |",
        ]
    )
    seen_cases: set[str] = set()
    for row in brief["case_rows"]:
        if row["case_number"] in seen_cases:
            continue
        seen_cases.add(row["case_number"])
        lines.append(
            f"| [{row['case_number']}]({row['deep_link']}) | {row['vendor_name']} | `{row['status']}` | "
            f"{row['po_number']} | {row['invoice_number']} | {_fmt_money(row['billed_total'])} | "
            f"{_fmt_money(row['net_payable'])} | {_fmt_money(row['quantified_risk_impact'])} |"
        )
    return "\n".join(lines) + "\n"


def render_brief_csv(brief: dict[str, Any]) -> str:
    buf = io.StringIO()
    fieldnames = [
        "Urgency_Rank",
        "Case_Number",
        "Status",
        "Vendor_Name",
        "Vendor_Tier",
        "Invoice_Number",
        "PO_Number",
        "GRN_Numbers",
        "Billed_Total",
        "Net_Payable",
        "Quantified_Risk_Impact",
        "Discrepancy_Type",
        "Severity",
        "Line_Or_Clause_Citation",
        "Metric_Proof",
        "Policy_Citation",
        "Audit_Log_Citation",
        "Document_SHA256",
        "Deep_Link",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for row in brief["case_rows"]:
        writer.writerow(
            {
                "Urgency_Rank": row["urgency_rank"],
                "Case_Number": row["case_number"],
                "Status": row["status"],
                "Vendor_Name": row["vendor_name"],
                "Vendor_Tier": row["vendor_tier"],
                "Invoice_Number": row["invoice_number"],
                "PO_Number": row["po_number"],
                "GRN_Numbers": row["grn_numbers"],
                "Billed_Total": row["billed_total"],
                "Net_Payable": row["net_payable"],
                "Quantified_Risk_Impact": row["quantified_risk_impact"],
                "Discrepancy_Type": row["discrepancy_type"],
                "Severity": row["severity"],
                "Line_Or_Clause_Citation": row["line_or_clause_citation"],
                "Metric_Proof": row["metric_proof"],
                "Policy_Citation": row["policy_citation"],
                "Audit_Log_Citation": row["audit_log_citation"],
                "Document_SHA256": row["document_sha256"],
                "Deep_Link": row["deep_link"],
            }
        )
    return buf.getvalue()


def _draw_wrapped_text(
    c: canvas.Canvas,
    text: str,
    x: float,
    y: float,
    max_width: float,
    font_name: str,
    font_size: float,
    leading: float,
    color=colors.HexColor("#1E293B"),
) -> float:
    c.setFont(font_name, font_size)
    c.setFillColor(color)
    wrapped = simpleSplit(text, font_name, font_size, max_width)
    for line in wrapped:
        c.drawString(x, y, line)
        y -= leading
    return y


def render_brief_pdf(brief: dict[str, Any]) -> bytes:
    """Render styled C-suite Executive Boardroom Brief PDF with cropped visual proof boxes."""
    m = brief["metrics"]
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    page_w, page_h = letter

    def draw_header_band() -> float:
        c.setFillColor(colors.HexColor("#0F172A"))
        c.rect(0, page_h - 86, page_w, 86, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 15)
        c.drawString(36, page_h - 34, "VeriLedger AP — Executive Boardroom Brief")
        c.setFont("Helvetica", 8.5)
        c.setFillColor(colors.HexColor("#94A3B8"))
        c.drawString(
            36,
            page_h - 50,
            f"Generated (UTC): {m['generated_at_utc']}   |   Docs Ingested: {m['total_documents_ingested']}   |   Cases: {m['total_cases_processed']}",
        )
        c.setFillColor(colors.HexColor("#1E293B"))
        c.roundRect(36, page_h - 74, page_w - 72, 18, 4, stroke=0, fill=1)
        c.setFillColor(colors.HexColor("#34D399"))
        c.setFont("Courier-Bold", 7.5)
        c.drawString(44, page_h - 68, f"RUN INTEGRITY SEAL SHA-256: {m['run_integrity_sha256']}")
        return page_h - 104

    y = draw_header_band()

    # 4-Column KPI Summary Cards
    kpis = [
        ("TOTAL BILLED / NET PAYABLE", f"{_fmt_money(m['total_billed_value_dec'])}", f"Net: {_fmt_money(m['total_net_payable_dec'])}", "#2563EB"),
        ("TOUCHLESS STP RATE", f"{m['touchless_rate_pct']}%", f"{m['auto_approved_count']}/{m['total_cases_processed']} Auto-Approved", "#0284C7"),
        ("OVERBILL & FRAUD STOPPED", f"{_fmt_money(Decimal(m['overbilling_prevented_dec']) + Decimal(m['fraud_prevented_dec']))}", f"Risk Exposure: {_fmt_money(m['total_risk_exposure_dec'])}", "#E11D48"),
        ("EARLY DISCOUNTS", f"{_fmt_money(m['early_discounts_captured_dec'])} Captured", f"At Risk: {_fmt_money(m['early_discounts_at_risk_dec'])}", "#059669"),
    ]
    card_gap = 10
    card_w = (page_w - 72 - (card_gap * 3)) / 4
    card_h = 54
    for i, (label, main_v, sub_v, accent) in enumerate(kpis):
        cx = 36 + i * (card_w + card_gap)
        c.setFillColor(colors.HexColor("#F8FAFC"))
        c.setStrokeColor(colors.HexColor("#E2E8F0"))
        c.roundRect(cx, y - card_h, card_w, card_h, 5, stroke=1, fill=1)
        c.setFillColor(colors.HexColor(accent))
        c.rect(cx, y - 3, card_w, 3, stroke=0, fill=1)
        c.setFillColor(colors.HexColor("#64748B"))
        c.setFont("Helvetica-Bold", 6.5)
        c.drawString(cx + 8, y - 15, label)
        c.setFillColor(colors.HexColor("#0F172A"))
        c.setFont("Helvetica-Bold", 10.5)
        c.drawString(cx + 8, y - 31, main_v[:20])
        c.setFillColor(colors.HexColor("#475569"))
        c.setFont("Helvetica", 7.2)
        c.drawString(cx + 8, y - 44, sub_v[:24])

    y -= card_h + 20

    # Section Heading: Top 3 Urgent Exceptions
    c.setFillColor(colors.HexColor("#0F172A"))
    c.setFont("Helvetica-Bold", 11.5)
    c.drawString(36, y, "Top 3 Urgent Exceptions (With Multi-Source & Visual Proof)")
    y -= 14

    top3 = brief["top_3_urgent_exceptions"]
    if not top3:
        c.setFillColor(colors.HexColor("#059669"))
        c.setFont("Helvetica", 9.5)
        c.drawString(36, y, "All active invoices passed 3-way reconciliation with zero pending exceptions.")
        y -= 24
    else:
        for item in top3:
            card_height = 178
            if y - card_height < 52:
                c.showPage()
                y = page_h - 42

            sev = item["severity"]
            sev_hex = "#E11D48" if sev in ("CRITICAL", "HIGH") else "#D97706"
            cit = item["citations"]

            # Outer Card
            c.setFillColor(colors.white)
            c.setStrokeColor(colors.HexColor("#CBD5E1"))
            c.roundRect(36, y - card_height, page_w - 72, card_height, 6, stroke=1, fill=1)

            # Card Header Band
            c.setFillColor(colors.HexColor("#F8FAFC"))
            c.rect(36, y - 24, page_w - 72, 24, stroke=0, fill=1)
            c.setFillColor(colors.HexColor(sev_hex))
            c.roundRect(44, y - 18, 56, 13, 3, stroke=0, fill=1)
            c.setFillColor(colors.white)
            c.setFont("Helvetica-Bold", 7)
            c.drawCentredString(72, y - 14, f"#{item['urgency_rank']} {sev}")

            c.setFillColor(colors.HexColor("#0F172A"))
            c.setFont("Helvetica-Bold", 9.5)
            c.drawString(108, y - 15, f"{item['case_number']} — {item['vendor_name'][:32]}")

            c.setFillColor(colors.HexColor("#BE123C"))
            c.setFont("Courier-Bold", 9)
            c.drawRightString(page_w - 44, y - 15, f"Impact: {_fmt_money(item['financial_impact'])}")

            # Interior Left (Citations) & Right (Cropped Visual Proof)
            left_x = 44
            left_w = 306
            right_x = 362
            right_w = page_w - 44 - right_x
            cy = y - 36

            cy = _draw_wrapped_text(
                c,
                f"Action: {item['recommended_action']}",
                left_x,
                cy,
                left_w,
                "Helvetica-Bold",
                7.6,
                9.5,
                color=colors.HexColor("#0F172A"),
            )
            cy -= 3
            cy = _draw_wrapped_text(
                c,
                f"Clause: {cit['line_or_clause_citation']}",
                left_x,
                cy,
                left_w,
                "Helvetica",
                7.2,
                9,
            )
            cy = _draw_wrapped_text(
                c,
                f"Metrics: {cit['metric_proof']}",
                left_x,
                cy,
                left_w,
                "Courier",
                6.8,
                8.8,
            )
            cy = _draw_wrapped_text(
                c,
                f"Policy: {cit['policy_citation']}",
                left_x,
                cy,
                left_w,
                "Helvetica",
                7.0,
                8.8,
            )
            cy = _draw_wrapped_text(
                c,
                f"Audit: {cit['audit_log_citation']}",
                left_x,
                cy,
                left_w,
                "Courier",
                6.6,
                8.5,
                color=colors.HexColor("#475569"),
            )
            c.setFillColor(colors.HexColor("#2563EB"))
            c.setFont("Helvetica", 6.8)
            c.drawString(left_x, max(y - card_height + 10, cy - 2), f"Inspect: {cit['deep_link_url'][:64]}")

            # Right Column: Visual Crop Image
            crop_bytes = cit.get("visual_crop_png_bytes")
            img_box_h = card_height - 42
            img_box_y = y - card_height + 10
            c.setFillColor(colors.HexColor("#F1F5F9"))
            c.setStrokeColor(colors.HexColor("#E2E8F0"))
            c.rect(right_x, img_box_y, right_w, img_box_h, stroke=1, fill=1)
            if crop_bytes:
                try:
                    reader = ImageReader(io.BytesIO(crop_bytes))
                    iw, ih = reader.getSize()
                    scale = min((right_w - 6) / max(1, iw), (img_box_h - 14) / max(1, ih))
                    dw, dh = iw * scale, ih * scale
                    c.drawImage(
                        reader,
                        right_x + (right_w - dw) / 2,
                        img_box_y + (img_box_h - dh) / 2 + 4,
                        width=dw,
                        height=dh,
                    )
                    c.setFillColor(colors.HexColor("#475569"))
                    c.setFont("Helvetica", 6)
                    c.drawCentredString(right_x + right_w / 2, img_box_y + 3, "Cropped Source Evidence Region")
                except Exception:
                    pass
            else:
                c.setFillColor(colors.HexColor("#64748B"))
                c.setFont("Helvetica", 7)
                c.drawCentredString(right_x + right_w / 2, img_box_y + img_box_h / 2, "Visual proof unavailable")

            y -= card_height + 12

    # Full Case Summary Table
    if y < 120:
        c.showPage()
        y = page_h - 48

    y -= 6
    c.setFillColor(colors.HexColor("#0F172A"))
    c.setFont("Helvetica-Bold", 11)
    c.drawString(36, y, "Complete Run Ledger")
    y -= 16

    def draw_table_header(cur_y: float) -> float:
        c.setFillColor(colors.HexColor("#F1F5F9"))
        c.rect(36, cur_y - 16, page_w - 72, 16, stroke=0, fill=1)
        c.setFillColor(colors.HexColor("#334155"))
        c.setFont("Helvetica-Bold", 7.2)
        c.drawString(42, cur_y - 11, "CASE #")
        c.drawString(125, cur_y - 11, "VENDOR")
        c.drawString(275, cur_y - 11, "STATUS")
        c.drawString(355, cur_y - 11, "INVOICE #")
        c.drawRightString(470, cur_y - 11, "BILLED")
        c.drawRightString(535, cur_y - 11, "NET PAYABLE")
        c.drawRightString(page_w - 40, cur_y - 11, "RISK")
        return cur_y - 24

    y = draw_table_header(y)
    seen_case_tbl: set[str] = set()
    for row in brief["case_rows"]:
        if row["case_number"] in seen_case_tbl:
            continue
        seen_case_tbl.add(row["case_number"])
        if y < 48:
            c.showPage()
            y = page_h - 48
            y = draw_table_header(y)

        c.setFont("Courier-Bold", 7.2)
        c.setFillColor(colors.HexColor("#0F172A"))
        c.drawString(42, y, row["case_number"][:16])
        c.setFont("Helvetica", 7.2)
        c.drawString(125, y, row["vendor_name"][:27])
        c.setFont("Helvetica-Bold", 7.0)
        c.drawString(275, y, row["status"][:14])
        c.setFont("Courier", 7.0)
        c.drawString(355, y, row["invoice_number"][:15])
        c.drawRightString(470, y, _fmt_money(row["billed_total"]))
        c.drawRightString(535, y, _fmt_money(row["net_payable"]))
        c.setFillColor(colors.HexColor("#BE123C" if Decimal(row["quantified_risk_impact"]) > 0 else "#475569"))
        c.drawRightString(page_w - 40, y, _fmt_money(row["quantified_risk_impact"]))
        c.setStrokeColor(colors.HexColor("#E2E8F0"))
        c.line(36, y - 5, page_w - 36, y - 5)
        y -= 15

    c.showPage()
    c.save()
    return buf.getvalue()
