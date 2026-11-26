import hashlib
import json
from pathlib import Path
from typing import Any

from app.config import settings
from synthetic_gen.image_degrader import render_skewed_grn_image
from synthetic_gen.pdf_templates import render_commercial_pdf


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _build_extracted_payload(spec: dict[str, Any], bboxes: dict[str, Any]) -> dict[str, Any]:
    """Assemble ground-truth ExtractedDocSchema JSON matching exact visual bboxes."""
    field_meta: dict[str, Any] = {}
    for fname, box in bboxes.get("fields", {}).items():
        val = spec.get(fname)
        if fname == "po_number":
            val = spec.get("po_number")
        field_meta[fname] = {
            "value": val,
            "confidence": spec.get("field_confidence", "0.985"),
            "bbox": box,
        }

    line_items = []
    for item in spec.get("line_items", []):
        line_items.append(
            {
                "line_id": item["line_id"],
                "sku": item.get("sku"),
                "description": item["description"],
                "quantity": item["quantity"],
                "accepted_quantity": item.get("accepted_quantity"),
                "rejected_quantity": item.get("rejected_quantity"),
                "rejection_reason": item.get("rejection_reason"),
                "uom": item.get("uom", "UNIT"),
                "pack_factor": item.get("pack_factor", "1"),
                "normalized_uom": item.get("normalized_uom", "UNIT"),
                "unit_price": item.get("unit_price", "0.00"),
                "line_total": item.get("line_total", "0.00"),
                "is_surcharge": False,
                "surcharge_category": None,
                "confidence": item.get("confidence", "0.975"),
                "bbox": bboxes.get("lines", {}).get(item["line_id"]),
            }
        )

    surcharges = []
    for s_idx, sur in enumerate(spec.get("surcharges", [])):
        surcharges.append(
            {
                "description": sur["description"],
                "category": sur["category"],
                "amount": sur["amount"],
                "confidence": sur.get("confidence", "0.980"),
                "bbox": bboxes.get("surcharges", {}).get(f"surcharge_{s_idx}"),
            }
        )

    return {
        "doc_type": spec["doc_type"],
        "doc_number": spec["doc_number"],
        "po_number": spec.get("po_number"),
        "vendor_name": spec["vendor_name"],
        "vendor_tax_id": spec.get("vendor_tax_id"),
        "vendor_bank_account": spec.get("vendor_bank_account"),
        "issue_date": spec.get("issue_date"),
        "due_date": spec.get("due_date"),
        "payment_terms": spec.get("payment_terms"),
        "currency": spec.get("currency", "USD"),
        "subtotal": spec.get("subtotal", "0.00"),
        "tax_amount": spec.get("tax_amount", "0.00"),
        "surcharges": surcharges,
        "grand_total": spec.get("grand_total", "0.00"),
        "line_items": line_items,
        "field_metadata": field_meta,
    }


def _scenario_specs() -> list[dict[str, Any]]:
    return [
        # ---------------- SCENARIO 1: Clean Touchless Match ----------------
        {
            "scenario_id": "1",
            "scenario_tag": "scenario_1",
            "filename": "SC1_PO_2026_101.pdf",
            "kind": "pdf",
            "doc_type": "PO",
            "doc_number": "PO-2026-101",
            "po_number": "PO-2026-101",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "vendor_bank_account": "US42-PREF-7721-0018",
            "issue_date": "2026-11-18",
            "due_date": "2026-12-18",
            "payment_terms": "2/10 Net 30",
            "subtotal": "2850.00",
            "tax_amount": "228.00",
            "surcharge_total": "0.00",
            "grand_total": "3078.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-PF-101",
                    "description": "Stainless Check Valve 1in NPT",
                    "quantity": "20",
                    "uom": "UNIT",
                    "unit_price": "120.00",
                    "line_total": "2400.00",
                },
                {
                    "line_id": "L2",
                    "sku": "SKU-PF-102",
                    "description": "High-Pressure PTFE Gasket Kit",
                    "quantity": "10",
                    "uom": "UNIT",
                    "unit_price": "45.00",
                    "line_total": "450.00",
                },
            ],
            "notes": "Standard PO — early payment discount 2/10 Net 30 eligible.",
        },
        {
            "scenario_id": "1",
            "scenario_tag": "scenario_1",
            "filename": "SC1_GRN_2026_101.jpg",
            "kind": "grn_image",
            "skew_strength": 0.35,
            "doc_type": "GRN",
            "doc_number": "GRN-2026-101",
            "po_number": "PO-2026-101",
            "vendor_name": "Precision Fluidics Corp.",
            "issue_date": "2026-11-21",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-PF-101",
                    "description": "Stainless Check Valve 1in NPT",
                    "quantity": "20",
                    "accepted_quantity": "20",
                    "rejected_quantity": "0",
                    "uom": "UNIT",
                },
                {
                    "line_id": "L2",
                    "sku": "SKU-PF-102",
                    "description": "High-Pressure PTFE Gasket Kit",
                    "quantity": "10",
                    "accepted_quantity": "10",
                    "rejected_quantity": "0",
                    "uom": "UNIT",
                },
            ],
            "notes": "All items inspected and accepted in full.",
        },
        {
            "scenario_id": "1",
            "scenario_tag": "scenario_1",
            "filename": "SC1_INV_2026_101.pdf",
            "kind": "pdf",
            "doc_type": "INVOICE",
            "doc_number": "INV-2026-101",
            "po_number": "PO-2026-101",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "vendor_bank_account": "US42-PREF-7721-0018",
            "issue_date": "2026-11-23",
            "due_date": "2026-12-23",
            "payment_terms": "2/10 Net 30",
            "subtotal": "2850.00",
            "tax_amount": "228.00",
            "surcharge_total": "0.00",
            "grand_total": "3078.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-PF-101",
                    "description": "Stainless Check Valve 1in NPT",
                    "quantity": "20",
                    "uom": "UNIT",
                    "unit_price": "120.00",
                    "line_total": "2400.00",
                },
                {
                    "line_id": "L2",
                    "sku": "SKU-PF-102",
                    "description": "High-Pressure PTFE Gasket Kit",
                    "quantity": "10",
                    "uom": "UNIT",
                    "unit_price": "45.00",
                    "line_total": "450.00",
                },
            ],
            "notes": "2% discount if paid within 10 days of invoice date.",
        },
        # ---------------- SCENARIO 2: Messy Reality Match ----------------
        {
            "scenario_id": "2",
            "scenario_tag": "scenario_2",
            "filename": "SC2_PO_2026_202.pdf",
            "kind": "pdf",
            "doc_type": "PO",
            "doc_number": "PO-2026-202",
            "po_number": "PO-2026-202",
            "vendor_name": "Titan Flow & Hydraulics Ltd.",
            "vendor_tax_id": "51-6039218",
            "vendor_bank_account": "US19-TITN-3302-8840",
            "issue_date": "2026-11-16",
            "due_date": "2026-12-16",
            "payment_terms": "Net 30",
            "subtotal": "5100.00",
            "tax_amount": "408.00",
            "surcharge_total": "0.00",
            "grand_total": "5508.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-HV-200",
                    "description": "Industrial Hydraulic Valve 2in",
                    "quantity": "60",
                    "uom": "UNIT",
                    "unit_price": "85.00",
                    "line_total": "5100.00",
                }
            ],
            "notes": "Deliver to Bay 2 in standard unit count.",
        },
        {
            "scenario_id": "2",
            "scenario_tag": "scenario_2",
            "filename": "SC2_GRN_2026_202.jpg",
            "kind": "grn_image",
            "skew_strength": 1.15,
            "doc_type": "GRN",
            "doc_number": "GRN-2026-202",
            "po_number": "PO-2026-202",
            "vendor_name": "Titan Flow & Hydraulics Ltd.",
            "issue_date": "2026-11-20",
            "field_confidence": "0.932",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-HV-200",
                    "description": "Hyd. Valve 2in Type-A",
                    "quantity": "60",
                    "accepted_quantity": "60",
                    "rejected_quantity": "0",
                    "uom": "UNIT",
                    "confidence": "0.925",
                }
            ],
            "notes": "Mobile dock photo — 5 cartons opened & counted = 60 units OK.",
        },
        {
            "scenario_id": "2",
            "scenario_tag": "scenario_2",
            "filename": "SC2_INV_2026_202.pdf",
            "kind": "pdf",
            "doc_type": "INVOICE",
            "doc_number": "INV-2026-202",
            "po_number": "PO-2026-202",
            "vendor_name": "Titan Flow & Hydraulics Ltd.",
            "vendor_tax_id": "51-6039218",
            "vendor_bank_account": "US19-TITN-3302-8840",
            "issue_date": "2026-11-22",
            "due_date": "2026-12-22",
            "payment_terms": "1/10 Net 30",
            "subtotal": "5100.00",
            "tax_amount": "408.00",
            "surcharge_total": "0.00",
            "grand_total": "5508.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "TFH-2IN-A",
                    "description": "2-inch Hyd. Valve Type-A (12 units/box)",
                    "quantity": "5",
                    "uom": "BOX (12 units/box)",
                    "pack_factor": "12",
                    "normalized_uom": "UNIT",
                    "unit_price": "1020.00",
                    "line_total": "5100.00",
                }
            ],
            "notes": "Billed as 5 sealed boxes x 12 units/box = 60 units.",
        },
        # ---------------- SCENARIO 3: Partial Delivery & Damaged Goods Overbill ----------------
        {
            "scenario_id": "3",
            "scenario_tag": "scenario_3",
            "filename": "SC3_PO_2026_303.pdf",
            "kind": "pdf",
            "doc_type": "PO",
            "doc_number": "PO-2026-303",
            "po_number": "PO-2026-303",
            "vendor_name": "Apex Industrial Supply Co.",
            "vendor_tax_id": "94-3829104",
            "vendor_bank_account": "US88-APEX-4410-9921",
            "issue_date": "2026-11-15",
            "due_date": "2026-12-15",
            "payment_terms": "Net 30",
            "subtotal": "14000.00",
            "tax_amount": "1120.00",
            "surcharge_total": "0.00",
            "grand_total": "15120.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-AX-900",
                    "description": "Servo Actuator Module XR-9",
                    "quantity": "100",
                    "uom": "UNIT",
                    "unit_price": "140.00",
                    "line_total": "14000.00",
                }
            ],
            "notes": "Ordered 100 units; bill only upon accepted warehouse receipt.",
        },
        {
            "scenario_id": "3",
            "scenario_tag": "scenario_3",
            "filename": "SC3_GRN_2026_303.jpg",
            "kind": "grn_image",
            "skew_strength": 0.75,
            "doc_type": "GRN",
            "doc_number": "GRN-2026-303",
            "po_number": "PO-2026-303",
            "vendor_name": "Apex Industrial Supply Co.",
            "issue_date": "2026-11-20",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-AX-900",
                    "description": "Servo Actuator Module XR-9",
                    "quantity": "80",
                    "accepted_quantity": "70",
                    "rejected_quantity": "10",
                    "rejection_reason": "10 units crushed/damaged in transit; 20 pending backorder",
                    "uom": "UNIT",
                }
            ],
            "notes": "Accepted 70 | Rejected 10 (Damaged) | 20 Backordered.",
        },
        {
            "scenario_id": "3",
            "scenario_tag": "scenario_3",
            "filename": "SC3_INV_2026_303.pdf",
            "kind": "pdf",
            "doc_type": "INVOICE",
            "doc_number": "INV-2026-303",
            "po_number": "PO-2026-303",
            "vendor_name": "Apex Industrial Supply Co.",
            "vendor_tax_id": "94-3829104",
            "vendor_bank_account": "US88-APEX-4410-9921",
            "issue_date": "2026-11-22",
            "due_date": "2026-12-22",
            "payment_terms": "Net 30",
            "subtotal": "14000.00",
            "tax_amount": "1120.00",
            "surcharge_total": "0.00",
            "grand_total": "15120.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-AX-900",
                    "description": "Servo Actuator Module XR-9",
                    "quantity": "100",
                    "uom": "UNIT",
                    "unit_price": "140.00",
                    "line_total": "14000.00",
                }
            ],
            "notes": "Full PO quantity billed prior to dock reconciliation.",
        },
        # ---------------- SCENARIO 4: Fraud & Duplicate Trap ----------------
        {
            "scenario_id": "4",
            "scenario_tag": "scenario_4",
            "filename": "SC4_INV_8841A.pdf",
            "kind": "pdf",
            "doc_type": "INVOICE",
            "doc_number": "INV-8841A",
            "po_number": "PO-2026-884",
            "vendor_name": "Meridian Precision Parts Inc.",
            "vendor_tax_id": "33-8472910",
            "vendor_bank_account": "US99-FRAUD-9901-7777",
            "issue_date": "2026-11-21",
            "due_date": "2026-12-21",
            "payment_terms": "Net 30",
            "subtotal": "6400.00",
            "tax_amount": "512.00",
            "surcharge_total": "0.00",
            "grand_total": "6912.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-MP-404",
                    "description": "CNC Machined Titanium Flange Ring 40mm",
                    "quantity": "40",
                    "uom": "UNIT",
                    "unit_price": "160.00",
                    "line_total": "6400.00",
                }
            ],
            "notes": "URGENT: Please remit payment to our updated treasury account.",
        },
        # ---------------- SCENARIO 5: Live NL Policy Re-Evaluation ----------------
        {
            "scenario_id": "5",
            "scenario_tag": "scenario_5",
            "filename": "SC5_PO_2026_505.pdf",
            "kind": "pdf",
            "doc_type": "PO",
            "doc_number": "PO-2026-505",
            "po_number": "PO-2026-505",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "vendor_bank_account": "US42-PREF-7721-0018",
            "issue_date": "2026-11-19",
            "due_date": "2026-12-19",
            "payment_terms": "2/10 Net 30",
            "subtotal": "5000.00",
            "tax_amount": "400.00",
            "surcharge_total": "0.00",
            "grand_total": "5400.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-PF-550",
                    "description": "Cryogenic Ball Valve 1.5in",
                    "quantity": "25",
                    "uom": "UNIT",
                    "unit_price": "200.00",
                    "line_total": "5000.00",
                }
            ],
            "notes": "Tier-1 Strategic Vendor PO.",
        },
        {
            "scenario_id": "5",
            "scenario_tag": "scenario_5",
            "filename": "SC5_GRN_2026_505.jpg",
            "kind": "grn_image",
            "skew_strength": 0.45,
            "doc_type": "GRN",
            "doc_number": "GRN-2026-505",
            "po_number": "PO-2026-505",
            "vendor_name": "Precision Fluidics Corp.",
            "issue_date": "2026-11-22",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-PF-550",
                    "description": "Cryogenic Ball Valve 1.5in",
                    "quantity": "25",
                    "accepted_quantity": "25",
                    "rejected_quantity": "0",
                    "uom": "UNIT",
                }
            ],
            "notes": "Received 25 units on express cold-chain carrier.",
        },
        {
            "scenario_id": "5",
            "scenario_tag": "scenario_5",
            "filename": "SC5_INV_2026_505.pdf",
            "kind": "pdf",
            "doc_type": "INVOICE",
            "doc_number": "INV-2026-505",
            "po_number": "PO-2026-505",
            "vendor_name": "Precision Fluidics Corp.",
            "vendor_tax_id": "77-1940281",
            "vendor_bank_account": "US42-PREF-7721-0018",
            "issue_date": "2026-11-23",
            "due_date": "2026-12-23",
            "payment_terms": "2/10 Net 30",
            "subtotal": "5000.00",
            "tax_amount": "400.00",
            "surcharge_total": "42.00",
            "grand_total": "5442.00",
            "line_items": [
                {
                    "line_id": "L1",
                    "sku": "SKU-PF-550",
                    "description": "Cryogenic Ball Valve 1.5in",
                    "quantity": "25",
                    "uom": "UNIT",
                    "unit_price": "200.00",
                    "line_total": "5000.00",
                }
            ],
            "surcharges": [
                {
                    "description": "Express Cold-Chain Freight Surcharge",
                    "category": "FREIGHT",
                    "amount": "42.00",
                }
            ],
            "notes": "Includes $42.00 expedited freight surcharge not listed on PO.",
        },
    ]


def generate_all_demo_artifacts(base_dir: Path | None = None) -> dict[str, Any]:
    """Generate all 5 scenario PDFs/JPGs and write SHA-256 ground-truth index."""
    root = base_dir or settings.generated_dir
    scenarios_dir = root / "scenarios"
    gt_dir = root / "ground_truth"
    scenarios_dir.mkdir(parents=True, exist_ok=True)
    gt_dir.mkdir(parents=True, exist_ok=True)

    index_by_hash: dict[str, Any] = {}
    manifest: list[dict[str, Any]] = []

    for idx, spec in enumerate(_scenario_specs()):
        out_file = scenarios_dir / spec["filename"]
        if spec["kind"] == "pdf":
            bboxes = render_commercial_pdf(out_file, spec)
            mime_type = "application/pdf"
        else:
            bboxes = render_skewed_grn_image(out_file, spec, seed=100 + idx)
            mime_type = "image/jpeg"

        sha = _sha256_file(out_file)
        extracted_gt = _build_extracted_payload(spec, bboxes)
        gt_file = gt_dir / f"{out_file.stem}.json"
        gt_file.write_text(json.dumps(extracted_gt, indent=2), encoding="utf-8")

        index_by_hash[sha] = extracted_gt
        manifest.append(
            {
                "scenario_id": spec["scenario_id"],
                "scenario_tag": spec["scenario_tag"],
                "doc_type": spec["doc_type"],
                "doc_number": spec["doc_number"],
                "file_path": str(out_file),
                "mime_type": mime_type,
                "sha256_hash": sha,
                "gt_path": str(gt_file),
            }
        )

    index_path = gt_dir / "ground_truth_index.json"
    index_path.write_text(json.dumps(index_by_hash, indent=2), encoding="utf-8")
    manifest_path = root / "demo_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    return {"generated_count": len(manifest), "manifest_path": str(manifest_path), "index_path": str(index_path)}


if __name__ == "__main__":
    result = generate_all_demo_artifacts()
    print(json.dumps(result, indent=2))
