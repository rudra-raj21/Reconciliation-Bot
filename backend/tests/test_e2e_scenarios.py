import json
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db.seed import seed_database
from app.db.session import Base
from app.services.audit_exporter import build_audit_pack_json, build_audit_pack_pdf
from app.services.ingestion import ingest_bytes_and_reconcile
from synthetic_gen.generator import generate_all_demo_artifacts


def test_phase2_scenarios_1_through_5_initial_outcomes(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'e2e_p2.db'}", future=True)

    @event.listens_for(engine, "connect")
    def _pragmas(conn, _rec):
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.close()

    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)()
    seed_database(db)

    summary = generate_all_demo_artifacts()
    manifest = json.loads(Path(summary["manifest_path"]).read_text(encoding="utf-8"))

    by_scenario: dict[str, list[dict]] = {}
    for entry in manifest:
        by_scenario.setdefault(entry["scenario_id"], []).append(entry)

    results_by_scenario: dict[str, object] = {}
    for sc_id in ["1", "2", "3", "4", "5"]:
        last_cases = []
        for entry in by_scenario[sc_id]:
            fpath = Path(entry["file_path"])
            _, cases = ingest_bytes_and_reconcile(
                db,
                file_bytes=fpath.read_bytes(),
                filename=fpath.name,
                mime_type=entry["mime_type"],
                ingestion_channel="DEMO",
                scenario_tag=entry["scenario_tag"],
                existing_file_path=fpath,
            )
            if cases:
                last_cases = cases
        assert last_cases, f"Scenario {sc_id} produced no cases"
        results_by_scenario[sc_id] = last_cases[-1]

    # Scenario 1: Clean Touchless Match -> AUTO_APPROVED + 2/10 Net 30 discount
    sc1 = results_by_scenario["1"]
    assert sc1.status == "AUTO_APPROVED"
    assert sc1.net_payable_amount == Decimal("3078.0000")
    assert sc1.discount_eligible_amount == Decimal("61.5600")
    assert sc1.annualized_yield_pct == Decimal("37.24")

    # Scenario 2: Messy Reality Match (skewed GRN + semantic + 5 boxes x 12) -> AUTO_APPROVED
    sc2 = results_by_scenario["2"]
    assert sc2.status == "AUTO_APPROVED"
    assert sc2.net_payable_amount == Decimal("5508.0000")
    assert "60" in (sc2.line_alignments_json[0].get("uom_conversion_note") or "")

    # Scenario 3: Partial Delivery & Damaged Goods Overbill -> DISPUTED (30 units = $4,536.00 prevented)
    sc3 = results_by_scenario["3"]
    assert sc3.status == "DISPUTED"
    assert sc3.overbill_prevented_amount == Decimal("4536.0000")
    assert sc3.discrepancies_json[0]["code"] == "DAMAGED_GOODS_BILLED"
    assert sc3.discrepancies_json[0]["grn_bbox"] is not None

    # Scenario 4: Fraud & Duplicate Trap -> QUARANTINED (BEC + Near-Duplicate)
    sc4 = results_by_scenario["4"]
    assert sc4.status == "QUARANTINED"
    assert sc4.fraud_prevented_amount == Decimal("6912.0000")
    codes4 = {d["code"] for d in sc4.discrepancies_json}
    assert codes4 == {"BEC_BANK_MISMATCH", "NEAR_DUPLICATE_INVOICE"}

    # Scenario 5: $42 Tier-1 Freight Surcharge initially held in QUARANTINED
    sc5 = results_by_scenario["5"]
    assert sc5.status == "QUARANTINED"
    assert sc5.discrepancies_json[0]["code"] == "UNPLANNED_SURCHARGE"

    # Audit Pack JSON + PDF export verification
    pack_json = build_audit_pack_json(db, sc3.id)
    assert len(pack_json["audit_timeline"]) >= 3
    pack_pdf = build_audit_pack_pdf(db, sc3.id)
    assert pack_pdf.startswith(b"%PDF")
