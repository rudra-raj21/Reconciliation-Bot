import json
import re
from decimal import Decimal

from google import genai
from google.genai import types

from app.config import settings
from app.db.models import DocumentLine


_ABBREV_MAP = {
    "hyd": "hydraulic",
    "hyd.": "hydraulic",
    "2in": "2 inch",
    "2-inch": "2 inch",
    "1in": "1 inch",
    "1.5in": "1.5 inch",
    "ss": "stainless",
    "ptfe": "ptfe",
    "qty": "quantity",
    "mod": "module",
    "type-a": "type a",
}


def _tokenize(text: str) -> set[str]:
    cleaned = text.lower()
    # Strip parenthetical pack descriptions like "(12 units/box)" before matching product name
    cleaned = re.sub(r"\([^)]*\)", " ", cleaned)
    raw_tokens = re.findall(r"[a-z0-9.\-]+", cleaned)
    out: set[str] = set()
    for tok in raw_tokens:
        mapped = _ABBREV_MAP.get(tok, tok)
        for sub in mapped.split():
            sub_clean = sub.strip(".-")
            if sub_clean:
                out.add(sub_clean)
    return out


def _token_similarity(a: str, b: str) -> float:
    ta = _tokenize(a)
    tb = _tokenize(b)
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    union = len(ta | tb)
    jaccard = inter / union
    overlap_min = inter / min(len(ta), len(tb))
    return (0.55 * jaccard) + (0.45 * overlap_min)


def _gemini_semantic_score(desc_a: str, desc_b: str) -> tuple[float, str]:
    client = genai.Client(api_key=settings.gemini_api_key)
    prompt = (
        f"Compare two industrial procurement line items.\nA: {desc_a}\nB: {desc_b}\n"
        'Return JSON {"score": 0.0_to_1.0, "reasoning": "short explanation"}'
    )
    resp = client.models.generate_content(
        model=settings.gemini_model,
        contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.0),
    )
    data = json.loads(resp.text or "{}")
    return float(data.get("score", 0.0)), str(data.get("reasoning", "Semantic LLM comparison"))


def match_line_to_pool(
    source_line: DocumentLine,
    candidates: list[DocumentLine],
) -> tuple[DocumentLine | None, Decimal, str]:
    """Match a line item against candidate PO/GRN lines using SKU + semantic token alignment."""
    if not candidates:
        return None, Decimal("0.000"), "No candidate lines available."

    if source_line.sku:
        for cand in candidates:
            if cand.sku and cand.sku.strip().upper() == source_line.sku.strip().upper():
                return cand, Decimal("1.000"), f"Exact SKU match ({source_line.sku})."

    best_cand: DocumentLine | None = None
    best_score = 0.0
    for cand in candidates:
        score = _token_similarity(source_line.description, cand.description)
        if score > best_score:
            best_score = score
            best_cand = cand

    if best_cand and best_score >= 0.55:
        shared = sorted(_tokenize(source_line.description) & _tokenize(best_cand.description))
        reason = (
            f"Semantic token alignment ({best_score:.0%} confidence) on shared terms: {', '.join(shared[:5])}."
        )
        return best_cand, Decimal(str(round(min(0.98, best_score + 0.12), 3))), reason

    if not settings.demo_mock_ai and settings.gemini_api_key:
        for cand in candidates:
            llm_score, llm_reason = _gemini_semantic_score(source_line.description, cand.description)
            if llm_score >= 0.72:
                return cand, Decimal(str(round(llm_score, 3))), llm_reason

    return None, Decimal("0.000"), f"No semantic line match found for '{source_line.description}'."
