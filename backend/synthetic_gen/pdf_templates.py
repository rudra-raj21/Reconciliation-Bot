from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas


PAGE_W, PAGE_H = letter  # 612 x 792 points


def _rl_to_bbox(x0: float, y0: float, x1: float, y1: float, page_number: int = 1) -> dict[str, Any]:
    """Convert ReportLab bottom-left coords (x0, y0, x1, y1) to normalized [0.0, 1.0] top-left BBox."""
    ymin = max(0.0, min(1.0, 1.0 - (y1 / PAGE_H)))
    ymax = max(0.0, min(1.0, 1.0 - (y0 / PAGE_H)))
    xmin = max(0.0, min(1.0, x0 / PAGE_W))
    xmax = max(0.0, min(1.0, x1 / PAGE_W))
    return {
        "page_number": page_number,
        "ymin": round(ymin, 5),
        "xmin": round(xmin, 5),
        "ymax": round(ymax, 5),
        "xmax": round(xmax, 5),
    }


def render_commercial_pdf(output_path: Path, spec: dict[str, Any]) -> dict[str, Any]:
    """Render a crisp PO, Invoice, or Credit Note PDF and return exact normalized bounding boxes."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(output_path), pagesize=letter)

    doc_type = spec["doc_type"]
    title_map = {
        "PO": "PURCHASE ORDER",
        "INVOICE": "VENDOR INVOICE",
        "CREDIT_NOTE": "VENDOR CREDIT NOTE",
        "GRN": "GOODS RECEIPT NOTE",
    }
    accent_map = {
        "PO": colors.HexColor("#1D4ED8"),
        "INVOICE": colors.HexColor("#0F172A"),
        "CREDIT_NOTE": colors.HexColor("#047857"),
        "GRN": colors.HexColor("#15803D"),
    }
    accent = accent_map.get(doc_type, colors.HexColor("#0F172A"))

    bboxes: dict[str, Any] = {"fields": {}, "lines": {}, "surcharges": {}}

    # Header Banner
    c.setFillColor(accent)
    c.rect(0, PAGE_H - 84, PAGE_W, 84, fill=1, stroke=0)

    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 20)
    c.drawString(42, PAGE_H - 46, title_map.get(doc_type, doc_type))
    c.setFont("Helvetica", 10)
    c.drawString(42, PAGE_H - 64, "Autonomous AP Reconciliation Demo Artifact")

    # Document Number & PO Ref box (top right)
    c.setFont("Helvetica-Bold", 12)
    doc_num_str = f"Doc #: {spec['doc_number']}"
    c.drawRightString(PAGE_W - 42, PAGE_H - 40, doc_num_str)
    bboxes["fields"]["doc_number"] = _rl_to_bbox(PAGE_W - 240, PAGE_H - 48, PAGE_W - 38, PAGE_H - 25)

    if spec.get("po_number"):
        c.setFont("Helvetica", 10)
        c.drawRightString(PAGE_W - 42, PAGE_H - 58, f"PO Ref: {spec['po_number']}")
        bboxes["fields"]["po_number"] = _rl_to_bbox(PAGE_W - 220, PAGE_H - 64, PAGE_W - 38, PAGE_H - 46)

    # Vendor & Billing Metadata Block
    y = PAGE_H - 118
    c.setFillColor(colors.HexColor("#F8FAFC"))
    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.roundRect(40, y - 82, PAGE_W - 80, 92, 6, fill=1, stroke=1)

    c.setFillColor(colors.HexColor("#475569"))
    c.setFont("Helvetica-Bold", 8)
    c.drawString(54, y - 4, "VENDOR DETAILS")
    c.drawString(330, y - 4, "DOCUMENT & PAYMENT METADATA")

    c.setFillColor(colors.HexColor("#0F172A"))
    c.setFont("Helvetica-Bold", 11)
    c.drawString(54, y - 20, spec["vendor_name"])
    bboxes["fields"]["vendor_name"] = _rl_to_bbox(50, y - 25, 310, y - 8)

    c.setFont("Helvetica", 9)
    c.drawString(54, y - 36, f"Tax ID: {spec.get('vendor_tax_id', 'N/A')}")
    bboxes["fields"]["vendor_tax_id"] = _rl_to_bbox(50, y - 42, 230, y - 28)

    bank_acct = spec.get("vendor_bank_account") or "N/A"
    c.setFont("Helvetica-Bold", 9)
    c.drawString(54, y - 54, f"Bank Account: {bank_acct}")
    bboxes["fields"]["vendor_bank_account"] = _rl_to_bbox(50, y - 60, 310, y - 44)

    c.setFont("Helvetica", 9)
    c.drawString(54, y - 70, f"Currency: {spec.get('currency', 'USD')}")

    # Right metadata column
    c.drawString(330, y - 20, f"Issue Date: {spec.get('issue_date', '2026-11-23')}")
    bboxes["fields"]["issue_date"] = _rl_to_bbox(326, y - 26, 520, y - 10)

    c.drawString(330, y - 36, f"Due Date: {spec.get('due_date', '2026-12-23')}")
    c.drawString(330, y - 54, f"Payment Terms: {spec.get('payment_terms', 'Net 30')}")
    bboxes["fields"]["payment_terms"] = _rl_to_bbox(326, y - 60, 540, y - 44)

    if spec.get("reference_invoice"):
        c.drawString(330, y - 70, f"Applies To Invoice: {spec['reference_invoice']}")

    # Line Items Table Header
    table_y = y - 115
    c.setFillColor(colors.HexColor("#1E293B"))
    c.rect(40, table_y, PAGE_W - 80, 22, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(48, table_y + 7, "LINE / SKU")
    c.drawString(130, table_y + 7, "DESCRIPTION")
    c.drawRightString(375, table_y + 7, "QTY / UOM")
    c.drawRightString(465, table_y + 7, "UNIT PRICE")
    c.drawRightString(562, table_y + 7, "LINE TOTAL")

    row_y = table_y - 24
    for idx, item in enumerate(spec.get("line_items", [])):
        bg = colors.HexColor("#FFFFFF") if idx % 2 == 0 else colors.HexColor("#F8FAFC")
        c.setFillColor(bg)
        c.setStrokeColor(colors.HexColor("#E2E8F0"))
        c.rect(40, row_y - 4, PAGE_W - 80, 24, fill=1, stroke=1)

        c.setFillColor(colors.HexColor("#0F172A"))
        c.setFont("Helvetica-Bold", 8.5)
        c.drawString(48, row_y + 5, item.get("sku") or item["line_id"])
        c.setFont("Helvetica", 8.5)
        c.drawString(130, row_y + 5, item["description"][:44])
        qty_display = f"{item['quantity']} {item.get('uom', 'UNIT')}"
        c.drawRightString(375, row_y + 5, qty_display)
        c.drawRightString(465, row_y + 5, f"${item['unit_price']}")
        c.setFont("Helvetica-Bold", 8.5)
        c.drawRightString(562, row_y + 5, f"${item['line_total']}")

        bboxes["lines"][item["line_id"]] = _rl_to_bbox(38, row_y - 4, PAGE_W - 38, row_y + 20)
        row_y -= 26

    # Surcharges section (if any)
    for s_idx, sur in enumerate(spec.get("surcharges", [])):
        c.setFillColor(colors.HexColor("#FFFBEB"))
        c.setStrokeColor(colors.HexColor("#F59E0B"))
        c.rect(40, row_y - 4, PAGE_W - 80, 24, fill=1, stroke=1)
        c.setFillColor(colors.HexColor("#92400E"))
        c.setFont("Helvetica-Bold", 8.5)
        c.drawString(48, row_y + 5, f"SURCHARGE ({sur['category']})")
        c.setFont("Helvetica", 8.5)
        c.drawString(165, row_y + 5, sur["description"])
        c.setFont("Helvetica-Bold", 8.5)
        c.drawRightString(562, row_y + 5, f"${sur['amount']}")
        bboxes["surcharges"][f"surcharge_{s_idx}"] = _rl_to_bbox(38, row_y - 4, PAGE_W - 38, row_y + 20)
        row_y -= 26

    # Totals Summary Box
    tot_y = row_y - 22
    c.setFillColor(colors.HexColor("#F8FAFC"))
    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.roundRect(350, tot_y - 68, 222, 82, 6, fill=1, stroke=1)

    c.setFillColor(colors.HexColor("#334155"))
    c.setFont("Helvetica", 9.5)
    c.drawString(364, tot_y - 4, "Subtotal:")
    c.drawRightString(560, tot_y - 4, f"${spec['subtotal']}")
    bboxes["fields"]["subtotal"] = _rl_to_bbox(358, tot_y - 10, 566, tot_y + 8)

    c.drawString(364, tot_y - 22, "Tax (8%):")
    c.drawRightString(560, tot_y - 22, f"${spec['tax_amount']}")
    bboxes["fields"]["tax_amount"] = _rl_to_bbox(358, tot_y - 28, 566, tot_y - 12)

    surcharge_sum = spec.get("surcharge_total", "0.00")
    c.drawString(364, tot_y - 40, "Surcharges:")
    c.drawRightString(560, tot_y - 40, f"${surcharge_sum}")

    c.setStrokeColor(colors.HexColor("#94A3B8"))
    c.line(362, tot_y - 48, 562, tot_y - 48)

    c.setFillColor(accent)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(364, tot_y - 62, "GRAND TOTAL:")
    c.drawRightString(560, tot_y - 62, f"${spec['grand_total']}")
    bboxes["fields"]["grand_total"] = _rl_to_bbox(358, tot_y - 68, 566, tot_y - 49)

    # Footer note
    if spec.get("notes"):
        c.setFillColor(colors.HexColor("#475569"))
        c.setFont("Helvetica-Oblique", 8.5)
        c.drawString(42, 64, f"Notes: {spec['notes']}")

    c.showPage()
    c.save()
    return bboxes
