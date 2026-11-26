import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pymupdf

from app.schemas.document import (
    BBox,
    ExtractedDocSchema,
    ExtractedField,
    ExtractedLineItem,
    ExtractedSurcharge,
)
from app.services.policy_evaluator import normalize_surcharge_category
from app.services.uom_normalizer import parse_pack_factor


_MONEY_RE = re.compile(r"\$?\s*([+-]?\d{1,3}(?:,\d{3})*(?:\.\d{2,4})|[+-]?\d+(?:\.\d{2,4}))")
_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4})")
_SKU_RE = re.compile(r"^[A-Z]{2,}(?:-[A-Z0-9]+)+$|^[A-Z]{2,}[A-Z0-9\-]*\d+[A-Z0-9\-]*$")
_UOM_WORDS = {
    "UNIT", "UNITS", "EA", "EACH", "PC", "PCS", "BOX", "BOXES",
    "CARTON", "CARTONS", "CASE", "CASES", "PACK", "PACKS", "CTN", "SET", "KG",
}
_SURCHARGE_KEYWORDS = {
    "FREIGHT": ("freight", "shipping", "delivery", "carrier", "express", "handling"),
    "CUSTOMS": ("customs", "duty", "tariff", "import"),
    "FUEL": ("fuel", "diesel"),
    "RUSH": ("rush", "expedite", "expedited", "priority"),
}


def _clean_dec(raw: str) -> Decimal:
    cleaned = raw.replace(",", "").replace("$", "").strip()
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return Decimal("0")


def _clean_sku(raw: str | None) -> str | None:
    if not raw:
        return None
    s = re.sub(r"-\s+", "-", raw.strip())
    s = re.sub(r"\s+-", "-", s)
    return s or None


def _parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    m = _DATE_RE.search(raw)
    if not m:
        return None
    tok = m.group(1)
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m-%d-%Y", "%d/%m/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(tok, fmt).date()
        except ValueError:
            continue
    return None


def _group_words_into_rows(page: pymupdf.Page, page_number: int) -> list[dict[str, Any]]:
    """Cluster PyMuPDF word tuples into left-to-right visual rows (|y1 - y2| <= 4pt) with [0.0, 1.0] bboxes."""
    rect = page.rect
    w_pg = max(1.0, float(rect.width))
    h_pg = max(1.0, float(rect.height))
    words = page.get_text("words")
    if not words:
        return []

    sorted_words = sorted(words, key=lambda w: ((w[1] + w[3]) / 2.0, w[0]))
    rows: list[list[tuple[Any, ...]]] = []
    cur_row: list[tuple[Any, ...]] = []
    cur_cy: float | None = None

    for w in sorted_words:
        cy = (w[1] + w[3]) / 2.0
        if cur_cy is None or abs(cy - cur_cy) <= 4.0:
            cur_row.append(w)
            cur_cy = cy if cur_cy is None else (cur_cy * 0.7 + cy * 0.3)
        else:
            rows.append(sorted(cur_row, key=lambda item: item[0]))
            cur_row = [w]
            cur_cy = cy
    if cur_row:
        rows.append(sorted(cur_row, key=lambda item: item[0]))

    out: list[dict[str, Any]] = []
    for r in rows:
        x0 = min(item[0] for item in r)
        y0 = min(item[1] for item in r)
        x1 = max(item[2] for item in r)
        y1 = max(item[3] for item in r)
        out.append(
            {
                "text": " ".join(str(item[4]) for item in r),
                "words": r,
                "bbox": BBox(
                    page_number=page_number,
                    ymin=round(max(0.0, min(1.0, y0 / h_pg)), 5),
                    xmin=round(max(0.0, min(1.0, x0 / w_pg)), 5),
                    ymax=round(max(0.0, min(1.0, y1 / h_pg)), 5),
                    xmax=round(max(0.0, min(1.0, x1 / w_pg)), 5),
                ),
            }
        )
    return out


def _classify_header_text(text: str) -> str | None:
    upper = text.upper()
    if "CREDIT NOTE" in upper or "CREDIT MEMO" in upper or re.search(r"\bCN[\-_]\d+", upper):
        return "CREDIT_NOTE"
    if any(k in upper for k in ("TAX INVOICE", "VENDOR INVOICE", "COMMERCIAL INVOICE", "INVOICE", "BILL TO")) or re.search(
        r"\bINV[\-_][A-Z0-9]+", upper
    ):
        return "INVOICE"
    if any(k in upper for k in ("GOODS RECEIPT", "GRN", "DELIVERY RECEIPT", "PACKING SLIP", "RECEIVING SLIP", "RECEIVED QTY")):
        return "GRN"
    if ("PURCHASE ORDER" in upper or re.search(r"\bPO\s*(?:#|NO\.?|NUMBER)\b", upper)) and (
        "INVOICE" not in upper and "GOODS RECEIPT" not in upper
    ):
        return "PO"
    return None


def _detect_doc_type(page1_rows: list[dict[str, Any]], full_text: str, filename_hint: str) -> str:
    """Strictly classify doc_type from top 30% header block of page 1 in deterministic priority order."""
    top_rows = [r for r in page1_rows if r["bbox"].ymin <= 0.32]
    very_top_text = "\n".join(r["text"] for r in top_rows if r["bbox"].ymin <= 0.18)
    hit = _classify_header_text(very_top_text)
    if hit:
        return hit

    header_block = "\n".join(r["text"] for r in top_rows)
    hit = _classify_header_text(header_block)
    if hit:
        return hit

    hit = _classify_header_text(full_text[:1200])
    if hit:
        return hit

    fn_hit = _classify_header_text(filename_hint)
    return fn_hit or "INVOICE"


def _classify_surcharge(desc: str) -> str:
    return normalize_surcharge_category(None, desc)


def _is_line_header_row(cells: list[str]) -> bool:
    headers = [c.lower() for c in cells]
    joined = " | ".join(headers)
    has_desc = any(k in joined for k in ("description", "item desc", "item code", "sku"))
    has_qty_or_amt = any(k in joined for k in ("qty", "quantity", "ordered", "received", "rcvd", "accepted", "unit price", "line total", "amount"))
    return has_desc and has_qty_or_amt


def _build_col_map(header_cells: list[str], doc_type: str) -> dict[str, int]:
    headers = [c.lower().strip() for c in header_cells]
    col_map: dict[str, int] = {}
    for ci, h in enumerate(headers):
        if h in ("#", "line", "no"):
            col_map.setdefault("row_idx", ci)
        elif "sku" in h or "item code" in h or h == "code":
            col_map.setdefault("sku", ci)
        elif "desc" in h or ("item" in h and "code" not in h):
            col_map.setdefault("description", ci)
        elif "accepted" in h or "accept" in h:
            col_map.setdefault("accepted", ci)
        elif "rejected" in h or "reject" in h or "damaged" in h:
            col_map.setdefault("rejected", ci)
        elif "received" in h or "rcvd" in h:
            col_map["received"] = ci
        elif "ordered" in h:
            col_map["ordered"] = ci
        elif "qty" in h or "quantity" in h:
            col_map.setdefault("quantity", ci)
        elif "uom" in h or h == "unit":
            col_map.setdefault("uom", ci)
        elif "unit price" in h or "price" in h or "rate" in h:
            col_map.setdefault("unit_price", ci)
        elif "total" in h or "amount" in h:
            col_map.setdefault("line_total", ci)

    if doc_type == "GRN":
        if "received" in col_map:
            col_map["quantity"] = col_map["received"]
        elif "ordered" in col_map and "quantity" not in col_map:
            col_map["quantity"] = col_map["ordered"]
    else:
        if "ordered" in col_map and "quantity" not in col_map:
            col_map["quantity"] = col_map["ordered"]
        elif "received" in col_map and "quantity" not in col_map:
            col_map["quantity"] = col_map["received"]
    return col_map


def _extract_tables_with_cells(
    doc: pymupdf.Document,
    doc_type_hint: str,
) -> tuple[list[dict[str, Any]], list[tuple[str, str, BBox]], list[tuple[list[str], BBox]]]:
    """Use PyMuPDF find_tables() + rect clipping to extract structured line rows, kv pairs, and footer rows."""
    table_line_rows: list[dict[str, Any]] = []
    kv_pairs: list[tuple[str, str, BBox]] = []
    all_raw_table_rows: list[tuple[list[str], BBox]] = []

    for page_idx, page in enumerate(doc):
        page_num = page_idx + 1
        w_pg = float(page.rect.width)
        h_pg = float(page.rect.height)
        try:
            tables = page.find_tables().tables
        except Exception:
            tables = []

        for tab in tables:
            raw_rows: list[tuple[list[str], BBox]] = []
            for r_obj in tab.rows:
                cell_texts: list[str] = []
                for cbox in r_obj.cells:
                    if cbox is None:
                        cell_texts.append("")
                    else:
                        txt = page.get_text("text", clip=pymupdf.Rect(cbox)).strip()
                        cell_texts.append(re.sub(r"\s+", " ", txt))
                r_bbox = BBox(
                    page_number=page_num,
                    ymin=round(max(0.0, min(1.0, r_obj.bbox[1] / max(1.0, h_pg))), 5),
                    xmin=round(max(0.0, min(1.0, r_obj.bbox[0] / max(1.0, w_pg))), 5),
                    ymax=round(max(0.0, min(1.0, r_obj.bbox[3] / max(1.0, h_pg))), 5),
                    xmax=round(max(0.0, min(1.0, r_obj.bbox[2] / max(1.0, w_pg))), 5),
                )
                raw_rows.append((cell_texts, r_bbox))
                all_raw_table_rows.append((cell_texts, r_bbox))

            if not raw_rows:
                continue

            # Scan inside table for a line-item header row (handles merged metadata + line tables)
            header_idx: int | None = None
            for ri, (cells, _bbox) in enumerate(raw_rows):
                if _is_line_header_row(cells):
                    header_idx = ri
                    break

            if header_idx is None:
                for cells, r_bbox in raw_rows:
                    non_empty = [c.strip() for c in cells if c.strip()]
                    if len(non_empty) == 2:
                        kv_pairs.append((non_empty[0], non_empty[1], r_bbox))
                    elif len(cells) >= 2:
                        for ci in range(0, len(cells) - 1, 2):
                            k_txt, v_txt = cells[ci].strip(), cells[ci + 1].strip()
                            if k_txt and v_txt:
                                kv_pairs.append((k_txt, v_txt, r_bbox))
                continue

            col_map = _build_col_map(raw_rows[header_idx][0], doc_type_hint)
            for cells, r_bbox in raw_rows[header_idx + 1 :]:
                if not any(c.strip() for c in cells):
                    continue
                table_line_rows.append(
                    {
                        "cells": cells,
                        "col_map": col_map,
                        "bbox": r_bbox,
                        "joined": " ".join(c for c in cells if c),
                    }
                )

    return table_line_rows, kv_pairs, all_raw_table_rows


def _parse_table_row(
    entry: dict[str, Any],
    idx: int,
    doc_type: str,
    prev_item: ExtractedLineItem | None,
) -> tuple[ExtractedLineItem | None, ExtractedSurcharge | None, bool]:
    """Parse a table row. Returns (new_line, new_surcharge, was_continuation_merge)."""
    cells: list[str] = entry["cells"]
    col_map: dict[str, int] = entry["col_map"]
    bbox: BBox = entry["bbox"]

    def _cell(key: str) -> str:
        ci = col_map.get(key)
        return cells[ci].strip() if ci is not None and ci < len(cells) else ""

    joined = entry["joined"].strip()
    low_joined = joined.lower()

    # Stop / skip footer summary rows (subtotal, tax, grand total, balance)
    if any(
        s in low_joined
        for s in (
            "subtotal",
            "sales tax",
            "estimated sales tax",
            "grand total",
            "total amount due",
            "total invoice balance",
            "amount due",
            "balance due",
            "authorized freight",
        )
    ):
        return None, None, False

    # Surcharge footer or line row (e.g. "Express Freight & Handling Surcharge  $85.00")
    if any(k in low_joined for k in ("surcharge", "freight", "handling", "customs duty", "fuel charge", "rush fee")):
        m = _MONEY_RE.findall(joined)
        if m:
            amt = _clean_dec(m[-1])
            if amt > Decimal("0"):
                desc_clean = _MONEY_RE.sub("", joined).strip(" :$-") or "Ancillary Surcharge"
                return (
                    None,
                    ExtractedSurcharge(
                        description=desc_clean,
                        category=_classify_surcharge(desc_clean),  # type: ignore[arg-type]
                        amount=amt,
                        confidence=Decimal("0.930"),
                        bbox=bbox,
                    ),
                    False,
                )
        return None, None, False

    desc = _cell("description")
    sku = _clean_sku(_cell("sku"))
    qty_raw = _cell("quantity")
    acc_raw = _cell("accepted")
    rej_raw = _cell("rejected")
    up_raw = _cell("unit_price")
    lt_raw = _cell("line_total")
    uom_raw = _cell("uom") or "UNIT"

    # Continuation description row (e.g. "(316SS, Flanged)" or "Grease (1 Liter Tub)" with no qty/price/sku)
    if desc and not sku and not qty_raw and not up_raw and not lt_raw and not acc_raw and prev_item is not None:
        prev_item.description = f"{prev_item.description} {desc}".strip()
        return None, None, True

    if not desc and sku:
        desc = sku
        sku = None
    if not desc:
        return None, None, False

    unit_price = _clean_dec(up_raw) if up_raw else Decimal("0")
    line_total = _clean_dec(lt_raw) if lt_raw else Decimal("0")

    qty = Decimal("0")
    if qty_raw:
        qm = re.match(r"(\d+(?:\.\d+)?)\s*([A-Za-z]+.*)?", qty_raw)
        if qm:
            qty = Decimal(qm.group(1))
            if qm.group(2) and not _cell("uom"):
                uom_raw = qm.group(2).strip()
    elif doc_type != "GRN" and unit_price > Decimal("0") and line_total > Decimal("0"):
        # Handle merged "Description 60" when qty cell slipped into description cell
        tail_m = re.search(r"\s+(\d+(?:\.\d+)?)$", desc)
        if tail_m:
            cand_qty = Decimal(tail_m.group(1))
            if abs((cand_qty * unit_price) - line_total) <= Decimal("0.05"):
                qty = cand_qty
                desc = desc[: tail_m.start()].strip()
        if qty == Decimal("0"):
            qty = (line_total / unit_price).quantize(Decimal("0.0001"))

    if qty == Decimal("0"):
        qty = Decimal("1")

    accepted_qty = _clean_dec(acc_raw) if acc_raw and re.search(r"\d", acc_raw) else None
    rejected_qty = _clean_dec(rej_raw) if rej_raw and re.search(r"\d", rej_raw) else None

    if doc_type == "GRN":
        if accepted_qty is None:
            accepted_qty = qty
        if rejected_qty is None:
            rejected_qty = Decimal("0")
        return (
            ExtractedLineItem(
                line_id=f"L{idx}",
                sku=sku,
                description=desc,
                quantity=qty,
                accepted_quantity=accepted_qty,
                rejected_quantity=rejected_qty,
                uom=uom_raw.upper(),
                pack_factor=Decimal("1"),
                normalized_uom="UNIT",
                confidence=Decimal("0.935"),
                bbox=bbox,
            ),
            None,
            False,
        )

    if not lt_raw:
        line_total = qty * unit_price
    if unit_price == Decimal("0") and line_total > Decimal("0") and qty > Decimal("0"):
        unit_price = (line_total / qty).quantize(Decimal("0.0001"))

    inferred_pack, norm_uom, _ = parse_pack_factor(uom_raw, desc)
    return (
        ExtractedLineItem(
            line_id=f"L{idx}",
            sku=sku,
            description=desc,
            quantity=qty,
            accepted_quantity=accepted_qty,
            rejected_quantity=rejected_qty,
            uom=uom_raw,
            pack_factor=inferred_pack,
            normalized_uom=norm_uom,
            unit_price=unit_price,
            line_total=line_total,
            confidence=Decimal("0.935"),
            bbox=bbox,
        ),
        None,
        False,
    )


def _parse_financial_row(row: dict[str, Any], idx: int) -> ExtractedLineItem | None:
    text = row["text"].strip()
    low = text.lower()
    if any(
        stop in low
        for stop in (
            "subtotal",
            "tax",
            "grand total",
            "total due",
            "amount due",
            "balance due",
            "total invoice balance",
            "surcharges:",
            "line / sku",
            "unit price",
            "line total",
            "description",
        )
    ):
        return None
    if low.startswith("surcharge"):
        return None

    money_matches = list(_MONEY_RE.finditer(text))
    if not money_matches:
        return None

    last_m = money_matches[-1]
    if last_m.end() < len(text) - 3:
        return None

    line_total = _clean_dec(last_m.group(1))
    unit_price = line_total
    prefix_end = last_m.start()

    if len(money_matches) >= 2:
        prev_m = money_matches[-2]
        if prev_m.end() >= last_m.start() - 6:
            unit_price = _clean_dec(prev_m.group(1))
            prefix_end = prev_m.start()

    prefix = text[:prefix_end].strip()
    if not prefix:
        return None

    qty = Decimal("1")
    uom = "UNIT"
    tokens = prefix.split()

    pack_paren = re.search(r"(\w+)\s*\([^)]*units?/(?:box|carton|case|pack)[^)]*\)\s*$", prefix, re.I)
    if pack_paren:
        uom_cand = pack_paren.group(1).upper()
        if uom_cand in _UOM_WORDS:
            uom = pack_paren.group(0).strip()
            tokens = prefix[: pack_paren.start()].strip().split()
    elif tokens and tokens[-1].rstrip(".,").upper() in _UOM_WORDS:
        uom = tokens.pop().rstrip(".,").upper()

    if tokens:
        last_tok = tokens[-1].replace(",", "")
        if re.fullmatch(r"\d+(?:\.\d+)?", last_tok):
            qty = Decimal(last_tok)
            tokens.pop()

    if not tokens:
        return None

    # Strip leading line index ("1", "2") before SKU
    if len(tokens) >= 2 and re.fullmatch(r"\d{1,2}", tokens[0]):
        tokens = tokens[1:]

    sku: str | None = None
    if tokens and (_SKU_RE.match(tokens[0]) or re.fullmatch(r"L\d+", tokens[0], re.I)):
        sku = _clean_sku(tokens[0])
        desc_tokens = tokens[1:] or tokens
    else:
        desc_tokens = tokens

    description = " ".join(desc_tokens).strip()
    if not description:
        return None

    if unit_price == line_total and qty > Decimal("1") and len(money_matches) == 1:
        unit_price = (line_total / qty).quantize(Decimal("0.0001"))

    inferred_pack, norm_uom, _ = parse_pack_factor(uom, description)
    return ExtractedLineItem(
        line_id=f"L{idx}",
        sku=sku,
        description=description,
        quantity=qty,
        uom=uom,
        pack_factor=inferred_pack,
        normalized_uom=norm_uom,
        unit_price=unit_price,
        line_total=line_total,
        confidence=Decimal("0.910"),
        bbox=row["bbox"],
    )


def _parse_grn_rows(rows: list[dict[str, Any]]) -> list[ExtractedLineItem]:
    items: list[ExtractedLineItem] = []
    in_table = False
    for r in rows:
        txt = r["text"].strip()
        low = txt.lower()
        if any(h in low for h in ("rcvd", "accepted", "rejected", "received", "item description")):
            in_table = True
            continue
        if any(stop in low for stop in ("dock note", "notes:", "qc status", "subtotal", "total")):
            if low.startswith(("dock note", "notes:")):
                break
            continue
        if low.startswith("damage note:") and items:
            items[-1].rejection_reason = txt.split(":", 1)[1].strip()
            continue
        if not in_table:
            continue

        m = re.match(
            r"^(?P<desc>.+?)\s+(?P<q1>\d+(?:\.\d+)?)\s+(?P<q2>\d+(?:\.\d+)?)(?:\s+(?P<q3>\d+(?:\.\d+)?))?(?:\s+(?P<uom>[A-Za-z]+))?$",
            txt,
        )
        if not m:
            continue
        desc = m.group("desc").strip()
        q1 = Decimal(m.group("q1"))
        q2 = Decimal(m.group("q2"))
        q3 = Decimal(m.group("q3")) if m.group("q3") else Decimal("0")
        uom = (m.group("uom") or "UNIT").upper()
        parts = desc.split()
        sku = None
        if len(parts) >= 2 and (_SKU_RE.match(parts[0]) or re.fullmatch(r"L\d+", parts[0], re.I)):
            sku = _clean_sku(parts[0])
            desc = " ".join(parts[1:])

        items.append(
            ExtractedLineItem(
                line_id=f"L{len(items) + 1}",
                sku=sku,
                description=desc,
                quantity=q1,
                accepted_quantity=q2,
                rejected_quantity=q3,
                uom=uom,
                pack_factor=Decimal("1"),
                normalized_uom="UNIT",
                confidence=Decimal("0.900"),
                bbox=r["bbox"],
            )
        )
    return items


def extract_pdf_with_pymupdf(file_bytes: bytes, filename_hint: str = "document.pdf") -> ExtractedDocSchema:
    """Layout-aware PyMuPDF extractor: strict header doc_type, table + row Y-clustering, [0, 1] bboxes."""
    doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    all_rows: list[dict[str, Any]] = []
    page1_rows: list[dict[str, Any]] = []

    for page_idx, page in enumerate(doc):
        page_rows = _group_words_into_rows(page, page_idx + 1)
        if page_idx == 0:
            page1_rows = page_rows
        all_rows.extend(page_rows)

    full_text = "\n".join(r["text"] for r in all_rows)
    doc_type = _detect_doc_type(page1_rows, full_text, filename_hint)
    table_rows, kv_pairs, all_raw_table_rows = _extract_tables_with_cells(doc, doc_type)

    field_metadata: dict[str, ExtractedField] = {}

    def _find_field(
        patterns: list[re.Pattern[str]],
        field_key: str,
        *,
        kv_labels: tuple[str, ...] = (),
        next_line_labels: tuple[str, ...] = (),
    ) -> str | None:
        for r in all_rows:
            for pat in patterns:
                m = pat.search(r["text"])
                if m:
                    val = m.group(1).strip().strip("#:")
                    if val:
                        field_metadata[field_key] = ExtractedField(
                            value=val,
                            confidence=Decimal("0.930"),
                            bbox=r["bbox"],
                        )
                        return val

        if kv_labels:
            for k_txt, v_txt, r_bbox in kv_pairs:
                k_low = k_txt.lower()
                if any(lbl in k_low for lbl in kv_labels):
                    val = v_txt.strip().lstrip("#: ")
                    if val:
                        field_metadata[field_key] = ExtractedField(
                            value=val,
                            confidence=Decimal("0.920"),
                            bbox=r_bbox,
                        )
                        return val

        if next_line_labels:
            for i, r in enumerate(all_rows[:-1]):
                r_low = r["text"].strip().lower().rstrip(":")
                if any(r_low == lbl or r_low.endswith(lbl) for lbl in next_line_labels):
                    nxt = all_rows[i + 1]
                    if nxt["bbox"].page_number == r["bbox"].page_number and (nxt["bbox"].ymin - r["bbox"].ymax) <= 0.05:
                        val = nxt["text"].strip()
                        if val:
                            field_metadata[field_key] = ExtractedField(
                                value=val,
                                confidence=Decimal("0.900"),
                                bbox=nxt["bbox"],
                            )
                            return val
        return None

    doc_num_patterns_by_type: dict[str, list[re.Pattern[str]]] = {
        "INVOICE": [
            re.compile(r"(?:Tax\s*|Vendor\s*|Commercial\s*)?Invoice\s*(?:Number|No\.?|#)\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-_/]{2,})", re.I),
            re.compile(r"Doc\s*#\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-_/]{2,})", re.I),
            re.compile(r"\b(INV[\-_][A-Z0-9\-]+)\b", re.I),
        ],
        "GRN": [
            re.compile(r"(?:GRN|Goods\s*Receipt|Delivery\s*Receipt|Packing\s*Slip|Receipt)\s*(?:Number|No\.?|#)\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-_/]{2,})", re.I),
            re.compile(r"Doc\s*#\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-_/]{2,})", re.I),
            re.compile(r"\b(GRN[\-_][A-Z0-9\-]+)\b", re.I),
        ],
        "CREDIT_NOTE": [
            re.compile(r"(?:Credit\s*(?:Note|Memo)|CN)\s*(?:Number|No\.?|#)\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-_/]{2,})", re.I),
            re.compile(r"Doc\s*#\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-_/]{2,})", re.I),
            re.compile(r"\b(CN[\-_][A-Z0-9\-]+)\b", re.I),
        ],
        "PO": [
            re.compile(r"(?:Purchase\s*Order|P\.O\.|PO)\s*(?:Number|No\.?|#)\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-_/]{2,})", re.I),
            re.compile(r"Doc\s*#\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-_/]{2,})", re.I),
            re.compile(r"\b(PO[\-_][A-Z0-9\-]+)\b", re.I),
        ],
    }

    doc_number = _find_field(
        doc_num_patterns_by_type[doc_type],
        "doc_number",
        kv_labels=("invoice number", "invoice #", "grn number", "grn #", "po number", "purchase order", "credit note #", "doc #"),
        next_line_labels=("invoice number", "invoice no", "invoice #", "grn number", "grn #", "po number", "purchase order #"),
    ) or Path(filename_hint).stem.upper()

    if doc_type == "PO":
        po_number = doc_number
        if "doc_number" in field_metadata:
            field_metadata["po_number"] = field_metadata["doc_number"]
    else:
        po_number = _find_field(
            [
                re.compile(
                    r"(?:Linked\s*PO|Customer\s*PO\s*(?:#|No\.?|Number)?|PO\s*Reference|PO\s*Ref\.?|PO\s*Number|PO\s*No\.?|PO\s*#|Purchase\s*Order\s*(?:Ref\.?|Number|No\.?|#)?|Order\s*(?:Ref\.?|Number|No\.?))\s*[:\-]?\s*(?:PO\s*#?\s*)?([A-Z0-9][A-Z0-9\-_/]{2,})",
                    re.I,
                ),
            ],
            "po_number",
            kv_labels=("linked po", "customer po", "po ref", "po reference", "po number", "po #", "purchase order", "order no"),
            next_line_labels=("linked po", "po ref", "po reference", "po number", "po #", "purchase order", "order no"),
        )

    # Extract Vendor Name carefully without grabbing "Instructions to Vendor:" prose
    vendor_name = _find_field(
        [
            re.compile(
                r"(?:From\s+Vendor|Vendor\s+Name|Beneficiary|Supplier|Bill\s*From)\s*[:\-]\s*(.+?)(?:\s*\||\s+(?:Invoice\s*(?:Number|No\.?|#)|PO\s*(?:Ref|Reference|Number|No\.?|#)|Issue\s*Date|Date)|$)",
                re.I,
            ),
            re.compile(r"^(?:Vendor)\s*[:\-]\s*(.+?)(?:\s{2,}|Invoice\s*(?:Number|No\.?|#)|Issue\s*Date|Date|PO\s*|$)", re.I),
            re.compile(r"Wire\s+payment\s+to\s+([^|\n]+?)(?:\s*\||$)", re.I),
        ],
        "vendor_name",
    )
    if not vendor_name:
        w_p1 = max(1.0, float(doc[0].rect.width))
        for i, r in enumerate(all_rows):
            txt_u = r["text"].strip().upper()
            if (
                re.match(r"^(?:VENDOR(?:\s+DETAILS)?|SUPPLIER(?:\s+DETAILS)?)\b", txt_u)
                and "INVOICE" not in txt_u
                and not txt_u.startswith("VENDOR CODE")
                and i + 1 < len(all_rows)
            ):
                nxt = all_rows[i + 1]
                # Take left-column words when VENDOR and SHIP TO / METADATA sit side-by-side
                left_words = [str(w[4]) for w in nxt["words"] if (float(w[0]) / w_p1) < 0.50]
                left_text = " ".join(left_words).strip() or nxt["text"]
                candidate = re.split(
                    r"\s+(?:Issue\s*Date|Date|Due\s*Date|Vendor\s*Code)\s*:",
                    left_text,
                    flags=re.I,
                )[0].strip()
                if candidate and not candidate.upper().startswith(("SHIP TO", "NORTHSTAR CENTRAL", "TAX ID")):
                    vendor_name = candidate
                    field_metadata["vendor_name"] = ExtractedField(
                        value=vendor_name,
                        confidence=Decimal("0.920"),
                        bbox=nxt["bbox"],
                    )
                    break
    if not vendor_name:
        for cells, r_bbox in all_raw_table_rows:
            for c in cells:
                m_sup = re.search(r"SUPPLIER DETAILS\s+(.+?)\s+(?:Vendor\s*Code|Packing\s*Slip|$)", c, re.I)
                if m_sup:
                    vendor_name = m_sup.group(1).strip()
                    field_metadata["vendor_name"] = ExtractedField(
                        value=vendor_name,
                        confidence=Decimal("0.910"),
                        bbox=r_bbox,
                    )
                    break
            if vendor_name:
                break
    if not vendor_name and doc_type in ("INVOICE", "CREDIT_NOTE"):
        for r in page1_rows[:4]:
            t_cand = r["text"].strip()
            if t_cand and not re.search(
                r"(?:INVOICE|CREDIT|TAX|RECEIPT|DOC\s*#|PO\s*REF|PO\s*#|AUTONOMOUS\s+AP|^\d+\s+|@)",
                t_cand,
                re.I,
            ):
                vendor_name = t_cand
                field_metadata["vendor_name"] = ExtractedField(
                    value=vendor_name,
                    confidence=Decimal("0.880"),
                    bbox=r["bbox"],
                )
                break
    vendor_name = vendor_name or "Unknown Vendor"

    vendor_tax_id = _find_field(
        [re.compile(r"(?:Tax\s*ID|TIN|EIN|VAT)\s*[:\-]?\s*([A-Z0-9\-]{4,})", re.I)],
        "vendor_tax_id",
        kv_labels=("tax id", "ein", "vat"),
    )
    vendor_bank_account = _find_field(
        [re.compile(r"(?:Bank\s*Account|Account\s*(?:No\.?|Number|#)|IBAN)\s*[:\-]?\s*([A-Z0-9\-]{6,})", re.I)],
        "vendor_bank_account",
        kv_labels=("bank account", "account number", "iban"),
    )
    issue_date_raw = _find_field(
        [re.compile(r"(?:Issue\s*Date|Invoice\s*Date|Receipt\s*Date|Order\s*Date)\s*[:\-]?\s*([0-9/\-]{6,10})", re.I)],
        "issue_date",
    )
    due_date_raw = _find_field(
        [re.compile(r"(?:Due\s*Date)\s*[:\-]?\s*([0-9/\-]{6,10})", re.I)],
        "due_date",
    )
    payment_terms = _find_field(
        [
            re.compile(r"\b(\d+(?:\.\d+)?/\d+\s+Net\s+\d+|Net\s+\d+)\b", re.I),
            re.compile(r"(?:Payment\s*Terms|Terms)\s*[:\-]\s*(.+)$", re.I),
        ],
        "payment_terms",
    )

    subtotal: Decimal | None = None
    tax_amount: Decimal | None = None
    grand_total: Decimal | None = None
    surcharges: list[ExtractedSurcharge] = []

    for r in all_rows:
        txt = r["text"].strip()
        low = txt.lower()
        if low.startswith(("surcharges:", "authorized freight", "freight / ancillary")):
            continue
        if low.startswith("surcharge") or (
            any(
                k in low
                for k in (
                    "freight & handling surcharge",
                    "express freight",
                    "freight surcharge",
                    "freight charge",
                    "shipping charge",
                    "shipping fee",
                    "rush surcharge",
                    "fuel surcharge",
                )
            )
            and "authorized" not in low
        ):
            m_amt = _MONEY_RE.findall(txt)
            if m_amt:
                amt = _clean_dec(m_amt[-1])
                if amt > Decimal("0"):
                    cat = _classify_surcharge(txt)
                    desc_clean = re.sub(r"^SURCHARGE\s*\([^)]*\)\s*", "", txt, flags=re.I)
                    desc_clean = _MONEY_RE.sub("", desc_clean).strip(" :$-") or f"{cat.title()} Surcharge"
                    surcharges.append(
                        ExtractedSurcharge(
                            description=desc_clean,
                            category=cat,  # type: ignore[arg-type]
                            amount=amt,
                            confidence=Decimal("0.920"),
                            bbox=r["bbox"],
                        )
                    )
            continue

        if re.search(r"\b(?:merchandise\s+)?subtotal\b", low):
            vals = _MONEY_RE.findall(txt)
            if vals:
                subtotal = _clean_dec(vals[-1])
                field_metadata["subtotal"] = ExtractedField(value=str(subtotal), confidence=Decimal("0.930"), bbox=r["bbox"])
        elif re.search(r"\b(?:estimated\s+sales\s+tax|sales\s+tax|tax)\b", low) and "tax id" not in low:
            vals = _MONEY_RE.findall(txt)
            if vals:
                tax_amount = _clean_dec(vals[-1])
                field_metadata["tax_amount"] = ExtractedField(value=str(tax_amount), confidence=Decimal("0.930"), bbox=r["bbox"])
        elif re.search(
            r"(?:grand\s*total|total\s*due|amount\s*due|balance\s*due|total\s*amount\s*due|total\s*invoice\s*balance|invoice\s*total|po\s*grand\s*total|po\s*total)",
            low,
        ):
            vals = _MONEY_RE.findall(txt)
            if vals:
                grand_total = _clean_dec(vals[-1])
                field_metadata["grand_total"] = ExtractedField(value=str(grand_total), confidence=Decimal("0.940"), bbox=r["bbox"])

    # Prefer layout-aware PyMuPDF table rows first; fall back to Y-clustered rows
    line_items: list[ExtractedLineItem] = []

    def _sur_key(desc_txt: str, amt_val: Decimal) -> tuple[str, str]:
        return (re.sub(r"[^a-z0-9]", "", desc_txt.lower()), str(amt_val.quantize(Decimal("0.01"))))

    seen_surcharges: set[tuple[str, str]] = {_sur_key(s.description, s.amount) for s in surcharges}

    if table_rows:
        for tr in table_rows:
            prev = line_items[-1] if line_items else None
            item_res, sur_res, _merged = _parse_table_row(tr, len(line_items) + 1, doc_type, prev)
            if sur_res is not None:
                key = _sur_key(sur_res.description, sur_res.amount)
                if key not in seen_surcharges:
                    seen_surcharges.add(key)
                    surcharges.append(sur_res)
            elif item_res is not None:
                line_items.append(item_res)

    if not line_items:
        if doc_type == "GRN":
            line_items = _parse_grn_rows(all_rows)
        if not line_items:
            for r in all_rows:
                parsed = _parse_financial_row(r, len(line_items) + 1)
                if parsed:
                    low_desc = parsed.description.lower()
                    if any(
                        k in low_desc
                        for k in ("freight", "shipping", "surcharge", "customs duty", "fuel charge", "rush fee")
                    ):
                        if parsed.line_total > Decimal("0"):
                            clean_desc = parsed.description.strip(" :$-")
                            key = _sur_key(clean_desc, parsed.line_total)
                            if key not in seen_surcharges:
                                seen_surcharges.add(key)
                                surcharges.append(
                                    ExtractedSurcharge(
                                        description=clean_desc,
                                        category=_classify_surcharge(clean_desc),  # type: ignore[arg-type]
                                        amount=parsed.line_total,
                                        confidence=Decimal("0.900"),
                                        bbox=parsed.bbox,
                                    )
                                )
                    else:
                        line_items.append(parsed)

    calc_sub = sum((ln.line_total for ln in line_items), Decimal("0"))
    final_sub = subtotal if subtotal is not None else calc_sub
    final_tax = tax_amount if tax_amount is not None else Decimal("0")
    final_sur = sum((s.amount for s in surcharges), Decimal("0"))
    final_grand = grand_total if grand_total is not None else (final_sub + final_tax + final_sur)

    return ExtractedDocSchema(
        doc_type=doc_type,  # type: ignore[arg-type]
        doc_number=doc_number,
        po_number=po_number,
        vendor_name=vendor_name,
        vendor_tax_id=vendor_tax_id,
        vendor_bank_account=vendor_bank_account,
        issue_date=_parse_date(issue_date_raw),
        due_date=_parse_date(due_date_raw),
        payment_terms=payment_terms,
        currency="USD",
        subtotal=final_sub,
        tax_amount=final_tax,
        surcharges=surcharges,
        grand_total=final_grand,
        line_items=line_items,
        field_metadata=field_metadata,
    )
