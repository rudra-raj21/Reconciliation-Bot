import json
import re
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types

from app.config import settings
from app.schemas.document import BBox, ExtractedDocSchema
from app.services.local_pdf_extractor import extract_pdf_with_pymupdf
from app.services.policy_evaluator import normalize_surcharge_category


_MOCK_FIXTURE_CACHE: dict[str, dict[str, Any]] = {}


def register_mock_fixture(sha256_hash: str, payload: dict[str, Any]) -> None:
    """Register an in-memory ground-truth payload (used for dynamically generated Credit Notes)."""
    _MOCK_FIXTURE_CACHE[sha256_hash] = payload


def _load_ground_truth_index() -> dict[str, Any]:
    index_path = settings.generated_dir / "ground_truth" / "ground_truth_index.json"
    if not index_path.exists():
        return {}
    return json.loads(index_path.read_text(encoding="utf-8"))


def _normalize_gemini_bboxes(raw: dict[str, Any]) -> dict[str, Any]:
    """Convert any Gemini [ymin, xmin, ymax, xmax] 0..1000 bbox lists into normalized BBox dicts."""

    def _conv(b: Any, default_page: int = 1) -> dict[str, Any] | None:
        if b is None:
            return None
        if isinstance(b, list) and len(b) == 4:
            return BBox.from_gemini_1000(default_page, b).model_dump()
        if isinstance(b, dict):
            page = int(b.get("page_number", default_page))
            coords = [b.get("ymin", 0), b.get("xmin", 0), b.get("ymax", 0), b.get("xmax", 0)]
            if any(float(c) > 1.0 for c in coords):
                return BBox.from_gemini_1000(page, coords).model_dump()
            return {
                "page_number": page,
                "ymin": max(0.0, min(1.0, float(coords[0]))),
                "xmin": max(0.0, min(1.0, float(coords[1]))),
                "ymax": max(0.0, min(1.0, float(coords[2]))),
                "xmax": max(0.0, min(1.0, float(coords[3]))),
            }
        return None

    for item in raw.get("line_items", []):
        if "bbox" in item:
            item["bbox"] = _conv(item["bbox"])
    for sur in raw.get("surcharges", []):
        if "bbox" in sur:
            sur["bbox"] = _conv(sur["bbox"])
    fmeta = raw.get("field_metadata", {})
    for fobj in fmeta.values():
        if isinstance(fobj, dict) and "bbox" in fobj:
            fobj["bbox"] = _conv(fobj["bbox"])
    return raw


_EXTRACTION_PROMPT = """You are an enterprise Accounts Payable Document Extraction engine.
Extract the attached PO, GRN, Invoice, or Credit Note into strict JSON matching:
{
  "doc_type": "PO|GRN|INVOICE|CREDIT_NOTE",
  "doc_number": "string",
  "po_number": "string or null",
  "vendor_name": "string",
  "vendor_tax_id": "string or null",
  "vendor_bank_account": "string or null",
  "issue_date": "YYYY-MM-DD or null",
  "due_date": "YYYY-MM-DD or null",
  "payment_terms": "string or null",
  "currency": "USD",
  "subtotal": "decimal string",
  "tax_amount": "decimal string",
  "surcharges": [{"description": "str", "category": "FREIGHT|CUSTOMS|FUEL|RUSH|OTHER", "amount": "decimal string", "confidence": "0.95", "bbox": [ymin, xmin, ymax, xmax]}],
  "grand_total": "decimal string",
  "line_items": [
    {
      "line_id": "L1",
      "sku": "string or null",
      "description": "string",
      "quantity": "decimal string",
      "accepted_quantity": "decimal string or null",
      "rejected_quantity": "decimal string or null",
      "rejection_reason": "string or null",
      "uom": "string",
      "pack_factor": "decimal string (e.g. '12' for '12 units/box', else '1')",
      "normalized_uom": "UNIT",
      "unit_price": "decimal string",
      "line_total": "decimal string",
      "confidence": "0.95",
      "bbox": [ymin, xmin, ymax, xmax]
    }
  ],
  "field_metadata": {
    "doc_number": {"value": "...", "confidence": "0.98", "bbox": [ymin, xmin, ymax, xmax]},
    "po_number": {"value": "...", "confidence": "0.98", "bbox": [ymin, xmin, ymax, xmax]},
    "vendor_name": {"value": "...", "confidence": "0.98", "bbox": [ymin, xmin, ymax, xmax]},
    "vendor_bank_account": {"value": "...", "confidence": "0.98", "bbox": [ymin, xmin, ymax, xmax]},
    "grand_total": {"value": "...", "confidence": "0.98", "bbox": [ymin, xmin, ymax, xmax]}
  }
}
All bbox coordinates MUST be [ymin, xmin, ymax, xmax] integers scaled 0..1000.
Do NOT perform arithmetic corrections; report exact printed figures as strings.
"""


def _extract_with_gemini(file_bytes: bytes, mime_type: str) -> ExtractedDocSchema:
    client = genai.Client(api_key=settings.gemini_api_key)
    response = client.models.generate_content(
        model=settings.gemini_model,
        contents=[
            types.Part.from_bytes(data=file_bytes, mime_type=mime_type),
            _EXTRACTION_PROMPT,
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.0,
        ),
    )
    text = response.text or "{}"
    cleaned = re.sub(r"^```json\s*|\s*```$", "", text.strip(), flags=re.I)
    raw = json.loads(cleaned)
    normalized = _normalize_gemini_bboxes(raw)
    return ExtractedDocSchema.model_validate(normalized)


def _local_fallback_extract(
    file_bytes: bytes,
    mime_type: str,
    sha256_hash: str,
    filename_hint: str,
) -> ExtractedDocSchema:
    if mime_type == "application/json" or filename_hint.lower().endswith(".json"):
        return ExtractedDocSchema.model_validate(json.loads(file_bytes.decode("utf-8")))

    if mime_type == "application/pdf" or filename_hint.lower().endswith(".pdf"):
        return extract_pdf_with_pymupdf(file_bytes, filename_hint=filename_hint)

    stem = Path(filename_hint).stem if filename_hint else ""
    if stem:
        candidate = settings.generated_dir / "ground_truth" / f"{stem}.json"
        if candidate.exists():
            return ExtractedDocSchema.model_validate(json.loads(candidate.read_text(encoding="utf-8")))

    raise ValueError(
        f"Unsupported offline raster image '{filename_hint}' (sha256={sha256_hash[:12]}). "
        "Switch Extraction Mode to Live Gemini 2.5 Flash with GEMINI_API_KEY configured for arbitrary raster images."
    )


def _normalize_surcharge_labels(doc: ExtractedDocSchema) -> ExtractedDocSchema:
    for sur in doc.surcharges:
        sur.category = normalize_surcharge_category(sur.category, sur.description)  # type: ignore[assignment]
    return doc


def extract_document(
    file_bytes: bytes,
    mime_type: str,
    sha256_hash: str,
    filename_hint: str = "",
) -> ExtractedDocSchema:
    """Hybrid IDP extractor:
    - DEMO_MOCK_AI=true: SHA-256 demo fixture -> Local PyMuPDF PDF/JSON extractor fallback.
    - DEMO_MOCK_AI=false & GEMINI_API_KEY set: Gemini Multimodal API -> Local PDF / fixture fallback.
    """
    if sha256_hash in _MOCK_FIXTURE_CACHE:
        return _normalize_surcharge_labels(ExtractedDocSchema.model_validate(_MOCK_FIXTURE_CACHE[sha256_hash]))

    gt_index = _load_ground_truth_index()

    if settings.demo_mock_ai or not settings.gemini_api_key:
        if sha256_hash in gt_index:
            return _normalize_surcharge_labels(ExtractedDocSchema.model_validate(gt_index[sha256_hash]))
        return _normalize_surcharge_labels(_local_fallback_extract(file_bytes, mime_type, sha256_hash, filename_hint))

    try:
        return _normalize_surcharge_labels(_extract_with_gemini(file_bytes, mime_type))
    except Exception:
        if sha256_hash in gt_index:
            return _normalize_surcharge_labels(ExtractedDocSchema.model_validate(gt_index[sha256_hash]))
        return _normalize_surcharge_labels(_local_fallback_extract(file_bytes, mime_type, sha256_hash, filename_hint))
