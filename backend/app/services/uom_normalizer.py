import re
from decimal import Decimal, ROUND_HALF_UP


_PACK_PATTERNS = [
    re.compile(r"(\d+(?:\.\d+)?)\s*(?:units?|pcs?|ea|each)?\s*(?:/|per)\s*(?:box|carton|case|pack|ctn)", re.I),
    re.compile(r"(?:box|carton|case|pack|ctn)\s*(?:of|x|\*)\s*(\d+(?:\.\d+)?)", re.I),
    re.compile(r"x\s*(\d+(?:\.\d+)?)\s*(?:units?|pcs?|ea)", re.I),
]

_CONTAINER_UOMS = {"BOX", "BOXES", "CARTON", "CARTONS", "CASE", "CASES", "PACK", "PACKS", "CTN"}


def parse_pack_factor(uom_raw: str, description: str, explicit_pack_factor: Decimal | None = None) -> tuple[Decimal, str, str]:
    """Deterministically infer or validate pack_factor and normalized base UOM.

    Returns (pack_factor, normalized_uom, explanation_note).
    """
    if explicit_pack_factor is not None and explicit_pack_factor > Decimal("1"):
        note = f"Pack factor {explicit_pack_factor} applied from UOM '{uom_raw}'"
        return explicit_pack_factor, "UNIT", note

    combined = f"{uom_raw} {description}"
    for pattern in _PACK_PATTERNS:
        m = pattern.search(combined)
        if m:
            factor = Decimal(m.group(1))
            if factor > Decimal("0"):
                return factor, "UNIT", f"Extracted pack factor {factor} units per {uom_raw.split()[0].upper()}"

    uom_token = (uom_raw or "UNIT").strip().upper()
    if uom_token in _CONTAINER_UOMS:
        return Decimal("1"), "UNIT", f"Container UOM '{uom_raw}' without explicit pack factor; defaulted to 1"

    return Decimal("1"), "UNIT", ""


def normalize_line_uom(
    quantity: Decimal,
    unit_price: Decimal,
    uom_raw: str,
    description: str,
    explicit_pack_factor: Decimal | None = None,
) -> dict[str, Decimal | str]:
    """Compute exact Decimal normalized quantity and unit price."""
    factor, base_uom, note = parse_pack_factor(uom_raw, description, explicit_pack_factor)
    norm_qty = (quantity * factor).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    norm_price = (unit_price / factor).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return {
        "pack_factor": factor,
        "normalized_uom": base_uom,
        "normalized_qty": norm_qty,
        "normalized_unit_price": norm_price,
        "note": note,
    }
