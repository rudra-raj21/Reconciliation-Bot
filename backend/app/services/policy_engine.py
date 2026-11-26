import json
import re
from decimal import Decimal
from typing import Any

from google import genai
from google.genai import types
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import Document, Policy, ReconciliationCase
from app.services.doc_linker import resolve_vendor
from app.services.erp_ledger import (
    broadcast_roi_update,
    upsert_gl_entry_for_case,
    void_gl_entry_for_case,
)
from app.services.reconciliation_engine import reconcile_invoice_case
from app.services.state_machine import record_audit_event


_PROTECTED_FRAUD_CODES = {"BEC_BANK_MISMATCH", "NEAR_DUPLICATE_INVOICE"}


def _deterministic_compile_nl_rule(natural_language_rule: str) -> dict[str, Any]:
    """Deterministic NL -> structured Policy AST compiler for DEMO_MOCK_AI=true."""
    text = natural_language_rule.strip()
    lower = text.lower()

    if any(k in lower for k in ("cfo", "director", "require approval", "escalate", "cfo approval")):
        action = "REQUIRE_CFO_APPROVAL"
    elif any(k in lower for k in ("quarantine", "block", "hold", "reject", "flag", "freeze")):
        action = "QUARANTINE"
    else:
        action = "AUTO_APPROVE"

    conditions: list[dict[str, Any]] = []

    if re.search(r"tier[\s\-_]*1", lower):
        conditions.append({"field": "vendor.tier", "op": "==", "value": "TIER_1"})
    elif re.search(r"tier[\s\-_]*2", lower):
        conditions.append({"field": "vendor.tier", "op": "==", "value": "TIER_2"})
    elif re.search(r"standard\s+vendor", lower):
        conditions.append({"field": "vendor.tier", "op": "==", "value": "STANDARD"})

    surcharge_cats: list[str] = []
    if any(w in lower for w in ("freight", "shipping", "delivery")):
        surcharge_cats.append("FREIGHT")
    if "customs" in lower or "duty" in lower:
        surcharge_cats.append("CUSTOMS")
    if "fuel" in lower:
        surcharge_cats.append("FUEL")
    if "rush" in lower or "expedited" in lower:
        surcharge_cats.append("RUSH")

    is_surcharge = bool(surcharge_cats) or any(w in lower for w in ("surcharge", "ancillary", "fee"))
    is_qty = any(w in lower for w in ("qty", "quantity", "units"))
    is_price = any(w in lower for w in ("unit price", "price", "%"))
    is_invoice_total = (
        not is_surcharge
        and not is_qty
        and not is_price
        and (
            any(k in lower for k in ("grand total", "invoice total", "total over", "total above", "total under"))
            or ("invoice" in lower and "variance" not in lower)
        )
    )

    if is_surcharge:
        scope = "SURCHARGE"
    elif is_invoice_total:
        scope = "INVOICE_TOTAL"
    elif is_qty:
        scope = "QTY_VARIANCE"
    elif is_price:
        scope = "PRICE_VARIANCE"
    else:
        scope = "TOTAL_VARIANCE"

    if surcharge_cats:
        conditions.append({"field": "surcharge.category", "op": "in", "value": surcharge_cats})

    amt_match = re.search(
        r"(under|below|less than|<=|<|up to|at most|not exceeding|over|above|exceeding|exceeds|more than|greater than|>=|>)\s*\$?\s*(\d[\d,]*(?:\.\d+)?)",
        lower,
    )
    if amt_match:
        kw, num = amt_match.group(1), amt_match.group(2).replace(",", "")
        if kw in ("under", "below", "less than", "<=", "<", "up to", "at most", "not exceeding"):
            op = "<="
        elif kw in (">=",):
            op = ">="
        else:
            op = ">"

        if scope == "SURCHARGE":
            field = "surcharge.amount"
        elif scope == "INVOICE_TOTAL":
            field = "invoice.grand_total"
        elif scope == "QTY_VARIANCE":
            field = "qty.variance_abs"
        else:
            field = "variance.abs_amount"

        val_str = f"{Decimal(num):.2f}" if scope != "QTY_VARIANCE" else str(Decimal(num))
        conditions.append({"field": field, "op": op, "value": val_str})

    pct_match = re.search(
        r"(?:(over|above|exceeding|exceeds|more than|greater than|>|under|below|less than|within|<=|<)\s*)?(\d+(?:\.\d+)?)\s*%",
        lower,
    )
    if pct_match:
        kw_p, pct_num = (pct_match.group(1) or "within").lower(), pct_match.group(2)
        op_p = ">" if kw_p in ("over", "above", "exceeding", "exceeds", "more than", "greater than", ">") else "<="
        pct_field = "qty.variance_pct" if scope == "QTY_VARIANCE" else "variance.pct"
        conditions.append({"field": pct_field, "op": op_p, "value": f"{Decimal(pct_num):.2f}"})

    if not conditions:
        conditions.append({"field": "variance.abs_amount", "op": "<=", "value": "50.00"})

    # Priority: 200 restrictive (QUARANTINE / REQUIRE_CFO_APPROVAL) > 150 custom permissive (AUTO_APPROVE) > 100 baseline
    priority = 200 if action in ("QUARANTINE", "REQUIRE_CFO_APPROVAL") else 150
    return {
        "scope": scope,
        "conditions": conditions,
        "action": action,
        "priority": priority,
    }


def compile_natural_language_policy(natural_language_rule: str) -> dict[str, Any]:
    """Dual-mode NL policy compiler: Gemini AST when DEMO_MOCK_AI=false, deterministic parser otherwise."""
    if not settings.demo_mock_ai and settings.gemini_api_key:
        try:
            client = genai.Client(api_key=settings.gemini_api_key)
            prompt = f"""Compile this Accounts Payable finance policy into strict JSON AST:
Rule: "{natural_language_rule}"
Schema:
{{
  "scope": "INVOICE_TOTAL | SURCHARGE | PRICE_VARIANCE | QTY_VARIANCE | TOTAL_VARIANCE",
  "conditions": [{{"field": "vendor.tier | invoice.grand_total | surcharge.category | surcharge.amount | variance.abs_amount | variance.pct | qty.variance_abs | qty.variance_pct", "op": "== | != | <= | < | >= | > | in", "value": "string or list"}}],
  "action": "AUTO_APPROVE | REQUIRE_CFO_APPROVAL | QUARANTINE",
  "priority": "200 for QUARANTINE/REQUIRE_CFO_APPROVAL, 150 for AUTO_APPROVE"
}}"""
            resp = client.models.generate_content(
                model=settings.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.0),
            )
            cleaned = re.sub(r"^```json\s*|\s*```$", "", (resp.text or "{}").strip(), flags=re.I)
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict) and "scope" in parsed and "conditions" in parsed:
                action = str(parsed.get("action", "AUTO_APPROVE")).upper()
                if action in ("QUARANTINE", "REQUIRE_CFO_APPROVAL") and int(parsed.get("priority", 0)) < 200:
                    parsed["priority"] = 200
                elif action == "AUTO_APPROVE" and int(parsed.get("priority", 0)) < 150:
                    parsed["priority"] = 150
                return parsed
        except Exception:
            pass

    return _deterministic_compile_nl_rule(natural_language_rule)


def _bind_case_vendor(db: Session, case: ReconciliationCase, inv: Document) -> None:
    """Ensure custom PDFs bind vendor_id by normalized vendor name or linked PO before policy evaluation."""
    if inv.vendor_id is None:
        matched_vendor = resolve_vendor(db, inv.vendor_name_raw, inv.vendor_tax_id_raw)
        if not matched_vendor and case.po_document_id:
            po_doc = db.get(Document, case.po_document_id)
            if po_doc:
                if po_doc.vendor_id is not None:
                    inv.vendor_id = po_doc.vendor_id
                else:
                    matched_vendor = resolve_vendor(db, po_doc.vendor_name_raw, po_doc.vendor_tax_id_raw)
                    if matched_vendor:
                        po_doc.vendor_id = matched_vendor.id
                        inv.vendor_id = matched_vendor.id
        elif matched_vendor:
            inv.vendor_id = matched_vendor.id

    if case.vendor_id is None and inv.vendor_id is not None:
        case.vendor_id = inv.vendor_id
    db.flush()


def re_evaluate_cases(db: Session, *, include_approved: bool = True) -> dict[str, Any]:
    """Bidirectional policy re-evaluation across QUARANTINED, INVESTIGATING, and (optionally) AUTO_APPROVED cases.

    Preserves manual human overrides (override_reason set), REJECTED cases, and critical fraud/duplicate holds.
    """
    target_statuses = ["QUARANTINED", "INVESTIGATING"]
    if include_approved:
        target_statuses.append("AUTO_APPROVED")

    cases = db.scalars(
        select(ReconciliationCase).where(
            ReconciliationCase.status.in_(target_statuses),
            (ReconciliationCase.scenario_tag.is_(None))
            | (ReconciliationCase.scenario_tag != "scenario_4_seed"),
        )
    ).all()

    evaluated = 0
    unchanged_count = 0
    promoted_to_approved: list[dict[str, Any]] = []
    demoted_to_quarantined: list[dict[str, Any]] = []
    skipped_fraud: list[str] = []

    for case in cases:
        if case.override_reason:
            unchanged_count += 1
            continue

        codes = {str(d.get("code", "")) for d in (case.discrepancies_json or [])}
        if codes & _PROTECTED_FRAUD_CODES:
            skipped_fraud.append(case.case_number)
            record_audit_event(
                db,
                step_name="POLICY_REEVAL_SKIPPED_FRAUD",
                message=f"Skipped policy re-evaluation for {case.case_number}: critical fraud/duplicate hold cannot be auto-waived.",
                case_id=case.id,
                case_number=case.case_number,
                document_id=case.invoice_document_id,
                actor="POLICY_ENGINE",
            )
            continue

        inv = db.get(Document, case.invoice_document_id)
        if not inv:
            continue

        _bind_case_vendor(db, case, inv)
        prev_status = case.status
        evaluated += 1
        updated_case = reconcile_invoice_case(db, inv, actor="POLICY_ENGINE")

        if updated_case.status == "AUTO_APPROVED":
            upsert_gl_entry_for_case(db, updated_case)
            if prev_status != "AUTO_APPROVED":
                promoted_to_approved.append(
                    {
                        "case_id": updated_case.id,
                        "case_number": updated_case.case_number,
                        "from_state": prev_status,
                        "to_state": updated_case.status,
                        "net_payable": str(updated_case.net_payable_amount),
                    }
                )
            else:
                unchanged_count += 1
        elif prev_status == "AUTO_APPROVED" and updated_case.status in ("QUARANTINED", "INVESTIGATING"):
            void_gl_entry_for_case(
                db,
                updated_case,
                reason=updated_case.root_cause_summary or "Demoted by stricter policy rule",
            )
            demoted_to_quarantined.append(
                {
                    "case_id": updated_case.id,
                    "case_number": updated_case.case_number,
                    "from_state": prev_status,
                    "to_state": updated_case.status,
                    "net_payable": str(updated_case.net_payable_amount),
                    "reason": updated_case.root_cause_summary,
                }
            )
        else:
            unchanged_count += 1

    db.commit()
    broadcast_roi_update(db)
    return {
        "evaluated_count": evaluated,
        "promoted_to_approved": promoted_to_approved,
        "demoted_to_quarantined": demoted_to_quarantined,
        "unchanged_count": unchanged_count,
        "flipped_count": len(promoted_to_approved) + len(demoted_to_quarantined),
        "flipped_cases": promoted_to_approved,
        "skipped_fraud_cases": skipped_fraud,
    }


def re_evaluate_held_cases(db: Session, *, include_approved: bool = True) -> dict[str, Any]:
    """Backwards-compatible alias delegating to bidirectional re_evaluate_cases()."""
    return re_evaluate_cases(db, include_approved=include_approved)
