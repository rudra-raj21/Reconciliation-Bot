import json
import re
from decimal import Decimal
from typing import Any

from google import genai
from google.genai import types
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import ReconciliationCase
from app.schemas.reconciliation import DiscrepancyItem
from app.services.state_machine import record_audit_event, transition_case_state


VALID_INTENTS = {
    "CREDIT_NOTE_PROMISED",
    "PARTIAL_SHIPMENT_CONFIRMED",
    "DISPUTE_REJECTED",
    "BANK_CHANGE_EXPLANATION",
    "GENERAL_REPLY",
}

_PROTECTED_FRAUD_CODES = {"BEC_BANK_MISMATCH", "NEAR_DUPLICATE_INVOICE"}


def _extract_amount(text: str) -> str | None:
    m = re.search(r"\$\s*([\d,]+(?:\.\d{1,2})?)", text)
    if not m:
        return None
    return m.group(1).replace(",", "")


def _extract_date_or_eta(text: str) -> str | None:
    patterns = [
        r"\b(20\d{2}-\d{2}-\d{2})\b",
        r"\bby\s+((?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|today|end of week|next week|eow|[a-z]{3,9}\s+\d{1,2}))\b",
        r"\b(in\s+\d+\s+(?:days?|hours?|weeks?|business days?))\b",
        r"\beta\s*[:\-]?\s*([a-z0-9,\-\s]{3,28})",
    ]
    lower = text.lower()
    for pat in patterns:
        m = re.search(pat, lower, re.I)
        if m:
            return m.group(1).strip().rstrip(".,;")
    return None


def _deterministic_parse_intent(
    body: str,
    subject: str = "",
    attachment_doc_types: list[str] | None = None,
) -> dict[str, Any]:
    combined = f"{subject}\n{body}".strip()
    lower = combined.lower()
    amt = _extract_amount(combined)
    eta = _extract_date_or_eta(combined)

    if attachment_doc_types and "CREDIT_NOTE" in attachment_doc_types:
        summary = f"Credit Note attached{f' for ${amt}' if amt else ''} resolving the billing variance."
        return {
            "detected_intent": "CREDIT_NOTE_PROMISED",
            "intent_confidence": Decimal("0.990"),
            "intent_summary": summary,
            "promised_amount": amt,
            "promised_date": eta,
            "backorder_eta": None,
        }

    # Check explicit rejection of dispute first so "reject credit note" doesn't classify as promised
    reject_phrases = (
        "dispute rejected",
        "reject the dispute",
        "reject your dispute",
        "reject this dispute",
        "cannot issue a credit",
        "cannot issue credit",
        "will not issue",
        "won't issue",
        "decline to issue",
        "declining the credit",
        "disagree with",
        "valid charge",
        "stands as billed",
        "correct as billed",
        "charges are valid",
        "delivered in full",
        "refuse credit",
        "no credit note",
    )
    if any(p in lower for p in reject_phrases) or (
        re.search(r"\b(reject|disagree|refuse|decline)\b", lower)
        and re.search(r"\b(dispute|claim|credit|deduction|charge)\b", lower)
    ):
        return {
            "detected_intent": "DISPUTE_REJECTED",
            "intent_confidence": Decimal("0.930"),
            "intent_summary": "Vendor rejected the AP dispute claim; escalated for human review.",
            "promised_amount": None,
            "promised_date": None,
            "backorder_eta": None,
        }

    bank_phrases = (
        "bank account",
        "routing number",
        "remittance account",
        "iban",
        "wire instructions",
        "ach details",
        "new bank",
        "changed bank",
        "treasury account",
        "beneficiary account",
    )
    if any(p in lower for p in bank_phrases) or (
        "bank" in lower and any(k in lower for k in ("changed", "updated", "switch", "verify", "mismatch"))
    ):
        return {
            "detected_intent": "BANK_CHANGE_EXPLANATION",
            "intent_confidence": Decimal("0.920"),
            "intent_summary": "Vendor provided a bank-detail explanation; BEC fraud hold remains locked pending manual treasury callback.",
            "promised_amount": None,
            "promised_date": None,
            "backorder_eta": None,
        }

    credit_phrases = (
        "credit note",
        "credit memo",
        "issuing credit",
        "issue a credit",
        "issue credit",
        "will credit",
        "sending a credit",
        "send a credit",
        "send cn",
        "cn-",
        "adjusted invoice",
        "revised invoice",
        "refund",
        "credit adjustment",
    )
    if any(p in lower for p in credit_phrases):
        parts = ["Credit Note promised"]
        if amt:
            parts.append(f"for ${amt}")
        if eta:
            parts.append(f"(expected {eta})")
        return {
            "detected_intent": "CREDIT_NOTE_PROMISED",
            "intent_confidence": Decimal("0.960"),
            "intent_summary": " ".join(parts) + ".",
            "promised_amount": amt,
            "promised_date": eta,
            "backorder_eta": None,
        }

    partial_phrases = (
        "backorder",
        "partial shipment",
        "short ship",
        "short-ship",
        "remaining units",
        "remaining qty",
        "remainder will ship",
        "split delivery",
        "eta",
        "next shipment",
        "dock receipt",
        "confirmed received",
    )
    if any(p in lower for p in partial_phrases):
        summary = f"Partial shipment confirmed{f' with backorder ETA {eta}' if eta else ''}."
        return {
            "detected_intent": "PARTIAL_SHIPMENT_CONFIRMED",
            "intent_confidence": Decimal("0.910"),
            "intent_summary": summary,
            "promised_amount": None,
            "promised_date": None,
            "backorder_eta": eta or "Pending schedule",
        }

    return {
        "detected_intent": "GENERAL_REPLY",
        "intent_confidence": Decimal("0.750"),
        "intent_summary": "General reply logged to case communication thread.",
        "promised_amount": amt,
        "promised_date": eta,
        "backorder_eta": None,
    }


def classify_inbound_reply(
    body: str,
    subject: str = "",
    attachment_doc_types: list[str] | None = None,
) -> dict[str, Any]:
    """Classify an inbound vendor/warehouse reply into a structured intent + metadata."""
    if not settings.demo_mock_ai and settings.gemini_api_key:
        try:
            client = genai.Client(api_key=settings.gemini_api_key)
            prompt = (
                "Classify this Accounts Payable inbound vendor/warehouse email reply.\n"
                "Return strict JSON with keys: detected_intent, confidence (0..1), summary, promised_amount, promised_date, backorder_eta.\n"
                "Allowed detected_intent values: CREDIT_NOTE_PROMISED, PARTIAL_SHIPMENT_CONFIRMED, DISPUTE_REJECTED, BANK_CHANGE_EXPLANATION, GENERAL_REPLY.\n\n"
                f"Subject: {subject}\n"
                f"Attachments: {attachment_doc_types or []}\n"
                f"Body:\n{body}"
            )
            resp = client.models.generate_content(
                model=settings.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.0,
                ),
            )
            parsed = json.loads(resp.text or "{}")
            intent = str(parsed.get("detected_intent", "GENERAL_REPLY")).upper()
            if intent in VALID_INTENTS:
                conf = Decimal(str(parsed.get("confidence", "0.90"))).quantize(Decimal("0.001"))
                conf = min(Decimal("1.000"), max(Decimal("0.000"), conf))
                return {
                    "detected_intent": intent,
                    "intent_confidence": conf,
                    "intent_summary": str(parsed.get("summary") or f"Classified as {intent}"),
                    "promised_amount": parsed.get("promised_amount"),
                    "promised_date": parsed.get("promised_date"),
                    "backorder_eta": parsed.get("backorder_eta"),
                }
        except Exception:
            pass

    return _deterministic_parse_intent(body, subject=subject, attachment_doc_types=attachment_doc_types)


def apply_intent_side_effects(
    db: Session,
    case: ReconciliationCase,
    intent_result: dict[str, Any],
    *,
    message_id: int | None = None,
) -> None:
    """Apply auditable workflow state updates from parsed inbound reply intent."""
    intent = intent_result["detected_intent"]
    summary = intent_result.get("intent_summary") or intent
    conf = str(intent_result.get("intent_confidence", "0.900"))

    record_audit_event(
        db,
        step_name="INBOUND_INTENT_DETECTED",
        message=f"Detected inbound intent {intent} ({conf}): {summary}",
        case_id=case.id,
        case_number=case.case_number,
        actor="BOT",
        payload={
            "message_id": message_id,
            "detected_intent": intent,
            "confidence": conf,
            "promised_amount": intent_result.get("promised_amount"),
            "promised_date": intent_result.get("promised_date"),
            "backorder_eta": intent_result.get("backorder_eta"),
        },
    )

    if intent == "CREDIT_NOTE_PROMISED":
        if "Credit Note Promised" not in (case.root_cause_summary or "") and case.status not in ("AUTO_APPROVED", "RESOLVED"):
            tag = "[Tag: Credit Note Promised"
            if intent_result.get("promised_amount"):
                tag += f" ${intent_result['promised_amount']}"
            if intent_result.get("promised_date"):
                tag += f" by {intent_result['promised_date']}"
            tag += "]"
            case.root_cause_summary = f"{case.root_cause_summary} {tag}".strip()

    elif intent == "PARTIAL_SHIPMENT_CONFIRMED":
        eta = intent_result.get("backorder_eta") or "Pending"
        tag = f"[Backorder ETA: {eta}]"
        if tag not in (case.root_cause_summary or ""):
            case.root_cause_summary = f"{case.root_cause_summary} {tag}".strip()

    elif intent == "DISPUTE_REJECTED":
        existing_discs = list(case.discrepancies_json or [])
        if not any(d.get("code") == "VENDOR_DISPUTED_CLAIM" for d in existing_discs):
            flag = DiscrepancyItem(
                code="VENDOR_DISPUTED_CLAIM",
                severity="HIGH",
                title="Vendor Rejected Dispute Claim (Human Escalation Required)",
                explanation=summary,
                financial_impact=case.overbill_prevented_amount or case.variance_amount,
                invoice_document_id=case.invoice_document_id,
                po_document_id=case.po_document_id,
            )
            existing_discs.append(flag.model_dump(mode="json"))
            case.discrepancies_json = existing_discs
        if "Escalated: Vendor Disputed Claim" not in (case.root_cause_summary or ""):
            case.root_cause_summary = f"{case.root_cause_summary} | Escalated: Vendor Disputed Claim".strip(" |")
        if case.status == "DISPUTED":
            transition_case_state(
                db,
                case,
                "QUARANTINED",
                step_name="DISPUTE_REJECTED_ESCALATED",
                message="Vendor rejected dispute claim; escalated case to QUARANTINED for AP Controller review.",
                actor="BOT",
                payload={"flag": "VENDOR_DISPUTED_CLAIM"},
            )

    elif intent == "BANK_CHANGE_EXPLANATION":
        # Explicitly never auto-clear BEC_BANK_MISMATCH fraud holds
        has_bec = any(
            d.get("code") in _PROTECTED_FRAUD_CODES
            for d in (case.discrepancies_json or [])
        )
        if has_bec:
            record_audit_event(
                db,
                step_name="BEC_HOLD_RETAINED",
                message="Bank change explanation logged, but critical BEC_BANK_MISMATCH hold remains enforced pending human verification.",
                case_id=case.id,
                case_number=case.case_number,
                actor="BOT",
            )
    db.flush()
