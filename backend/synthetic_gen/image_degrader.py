import random
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont


def _solve_homography(src: list[tuple[float, float]], dst: list[tuple[float, float]]) -> list[float]:
    """Solve 8-parameter perspective transform mapping src -> dst via Gaussian elimination."""
    matrix: list[list[float]] = []
    rhs: list[float] = []
    for (x, y), (u, v) in zip(src, dst, strict=True):
        matrix.append([x, y, 1.0, 0.0, 0.0, 0.0, -u * x, -u * y])
        rhs.append(u)
        matrix.append([0.0, 0.0, 0.0, x, y, 1.0, -v * x, -v * y])
        rhs.append(v)

    n = 8
    aug = [matrix[i] + [rhs[i]] for i in range(n)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        aug[col], aug[pivot] = aug[pivot], aug[col]
        div = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= div
        for row in range(n):
            if row != col and aug[row][col] != 0:
                factor = aug[row][col]
                for j in range(col, n + 1):
                    aug[row][j] -= factor * aug[col][j]
    return [aug[i][n] for i in range(n)]


def _apply_homography(coeffs: list[float], x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f, g, h = coeffs
    denom = g * x + h * y + 1.0
    return ((a * x + b * y + c) / denom, (d * x + e * y + f) / denom)


def _warp_bbox(
    box_px: tuple[float, float, float, float],
    fwd_coeffs: list[float],
    img_w: int,
    img_h: int,
    page_number: int = 1,
) -> dict[str, Any]:
    """Transform 4 corners of (x0, y0, x1, y1) through the exact forward perspective matrix."""
    x0, y0, x1, y1 = box_px
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    warped = [_apply_homography(fwd_coeffs, cx, cy) for cx, cy in corners]
    xs = [p[0] for p in warped]
    ys = [p[1] for p in warped]
    return {
        "page_number": page_number,
        "ymin": round(max(0.0, min(1.0, min(ys) / img_h)), 5),
        "xmin": round(max(0.0, min(1.0, min(xs) / img_w)), 5),
        "ymax": round(max(0.0, min(1.0, max(ys) / img_h)), 5),
        "xmax": round(max(0.0, min(1.0, max(xs) / img_w)), 5),
    }


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/SFNSMono.ttf",
        "/Library/Fonts/Arial Bold.ttf" if bold else "/Library/Fonts/Arial.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def render_skewed_grn_image(output_path: Path, spec: dict[str, Any], seed: int = 42) -> dict[str, Any]:
    """Render a warehouse GRN slip and apply realistic skew/perspective warp + warped bboxes."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    w, h = 1100, 1450
    base = Image.new("RGB", (w, h), (249, 247, 241))
    draw = ImageDraw.Draw(base)

    f_title = _load_font(34, bold=True)
    f_head = _load_font(22, bold=True)
    f_body = _load_font(20, bold=False)
    f_small = _load_font(17, bold=False)

    raw_boxes: dict[str, dict[str, tuple[float, float, float, float]]] = {
        "fields": {},
        "lines": {},
    }

    # Warehouse Receiving Stamp Header
    draw.rectangle([(40, 40), (w - 40, 165)], fill=(21, 128, 61))
    draw.text((68, 65), "WAREHOUSE GOODS RECEIPT NOTE (GRN)", fill=(255, 255, 255), font=f_title)
    draw.text((68, 114), "Receiving Dock #4 — Physical Inspection Slip", fill=(220, 252, 231), font=f_small)

    # Doc & PO Refs
    draw.rectangle([(40, 190), (w - 40, 380)], fill=(255, 255, 255), outline=(148, 163, 184), width=2)
    draw.text((64, 210), f"GRN Number: {spec['doc_number']}", fill=(15, 23, 42), font=f_head)
    raw_boxes["fields"]["doc_number"] = (56, 204, 520, 242)

    draw.text((64, 252), f"PO Reference: {spec['po_number']}", fill=(15, 23, 42), font=f_head)
    raw_boxes["fields"]["po_number"] = (56, 246, 520, 284)

    draw.text((64, 294), f"Vendor: {spec['vendor_name']}", fill=(15, 23, 42), font=f_body)
    raw_boxes["fields"]["vendor_name"] = (56, 288, 660, 324)

    draw.text((64, 334), f"Receipt Date: {spec.get('issue_date', '2026-11-22')}", fill=(51, 65, 85), font=f_body)
    raw_boxes["fields"]["issue_date"] = (56, 328, 460, 362)

    draw.text((680, 210), "QC STATUS: LOGGED", fill=(21, 128, 61), font=f_head)
    draw.text((680, 252), f"Inspector: M. Alvarez", fill=(51, 65, 85), font=f_body)

    # Table Header
    ty = 420
    draw.rectangle([(40, ty), (w - 40, ty + 48)], fill=(30, 41, 59))
    draw.text((58, ty + 13), "ITEM DESCRIPTION", fill=(255, 255, 255), font=f_small)
    draw.text((545, ty + 13), "RCVD", fill=(255, 255, 255), font=f_small)
    draw.text((650, ty + 13), "ACCEPTED", fill=(255, 255, 255), font=f_small)
    draw.text((795, ty + 13), "REJECTED", fill=(255, 255, 255), font=f_small)
    draw.text((925, ty + 13), "UOM", fill=(255, 255, 255), font=f_small)

    ry = ty + 60
    for item in spec.get("line_items", []):
        row_h = 115 if item.get("rejection_reason") else 74
        draw.rectangle([(40, ry), (w - 40, ry + row_h)], fill=(255, 255, 255), outline=(203, 213, 225), width=2)
        draw.text((58, ry + 16), item["description"][:38], fill=(15, 23, 42), font=f_body)
        draw.text((555, ry + 16), str(item["quantity"]), fill=(15, 23, 42), font=f_head)
        acc = item.get("accepted_quantity", item["quantity"])
        rej = item.get("rejected_quantity", "0")
        draw.text((675, ry + 16), str(acc), fill=(21, 128, 61), font=f_head)
        rej_color = (220, 38, 38) if str(rej) not in ("0", "0.0", "0.0000") else (71, 85, 105)
        draw.text((815, ry + 16), str(rej), fill=rej_color, font=f_head)
        draw.text((925, ry + 16), item.get("uom", "UNIT"), fill=(15, 23, 42), font=f_body)
        if item.get("rejection_reason"):
            draw.text(
                (58, ry + 62),
                f"DAMAGE NOTE: {item['rejection_reason']}",
                fill=(185, 28, 28),
                font=f_small,
            )
        raw_boxes["lines"][item["line_id"]] = (36, ry - 2, w - 36, ry + row_h + 2)
        ry += row_h + 16

    if spec.get("notes"):
        draw.rectangle([(40, ry + 20), (w - 40, ry + 115)], fill=(254, 249, 195), outline=(234, 179, 8), width=2)
        draw.text((60, ry + 45), f"DOCK NOTE: {spec['notes']}", fill=(113, 63, 18), font=f_body)

    # Apply realistic mobile-photo perspective skew (Guardrail #3)
    skew_strength = spec.get("skew_strength", 1.0)
    src_quad = [(0.0, 0.0), (float(w), 0.0), (float(w), float(h)), (0.0, float(h))]
    dx1 = 42.0 * skew_strength
    dy1 = 26.0 * skew_strength
    dx2 = 28.0 * skew_strength
    dy2 = 44.0 * skew_strength
    dst_quad = [
        (dx1, dy1),
        (w - dx2, dy1 + 14.0 * skew_strength),
        (w - 18.0 * skew_strength, h - dy2),
        (16.0 * skew_strength, h - 18.0 * skew_strength),
    ]

    # Pillow PERSPECTIVE takes dst -> src coefficients; forward bbox warp uses src -> dst
    inv_coeffs = _solve_homography(dst_quad, src_quad)
    fwd_coeffs = _solve_homography(src_quad, dst_quad)

    warped_img = base.transform(
        (w, h),
        Image.Transform.PERSPECTIVE,
        inv_coeffs,
        resample=Image.Resampling.BICUBIC,
        fillcolor=(218, 214, 206),
    )

    # Subtle mobile-camera noise & slight blur
    rng = random.Random(seed)
    px = warped_img.load()
    for _ in range(int(w * h * 0.035)):
        rx = rng.randint(0, w - 1)
        ry_px = rng.randint(0, h - 1)
        r, g, b = px[rx, ry_px]
        delta = rng.randint(-14, 14)
        px[rx, ry_px] = (
            max(0, min(255, r + delta)),
            max(0, min(255, g + delta)),
            max(0, min(255, b + delta)),
        )
    warped_img = warped_img.filter(ImageFilter.GaussianBlur(radius=0.45))
    warped_img.save(str(output_path), format="JPEG", quality=90)

    # Warp every recorded bounding box using the exact forward transform
    warped_bboxes: dict[str, Any] = {"fields": {}, "lines": {}, "surcharges": {}}
    for k, box in raw_boxes["fields"].items():
        warped_bboxes["fields"][k] = _warp_bbox(box, fwd_coeffs, w, h)
    for k, box in raw_boxes["lines"].items():
        warped_bboxes["lines"][k] = _warp_bbox(box, fwd_coeffs, w, h)
    return warped_bboxes
