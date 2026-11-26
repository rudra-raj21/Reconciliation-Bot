# Autonomous Three-Way Invoice, PO & GRN Reconciliation Bot

A hybrid AI + deterministic Accounts Payable (AP) verification platform that ingests unstructured Purchase Orders (POs), mobile-photo Goods Receipt Notes (GRNs), Vendor Invoices, and Credit Notes, aligns line items semantically, enforces exact Python `Decimal` arithmetic and N-to-M PO ledger controls, blocks BEC fraud & near-duplicates, compiles plain-English finance policies, and resolves vendor disputes end-to-end.

---

## Core Architecture

- **Hybrid AI + Deterministic Boundary:**
  - **AI Layer (`gemini-2.5-flash` via `google-genai` or `DEMO_MOCK_AI=true`):** Multimodal PDF/image extraction with normalized `[0.0, 1.0]` bounding boxes, semantic SKU/description alignment, UOM pack-factor extraction, and natural-language policy compilation.
  - **Deterministic Core (Python `Decimal` only):** Line/subtotal/tax arithmetic, `ExactDecimal` SQLite `TEXT` storage (zero float conversion), idempotent `PoLineLedgerEntry` -> `PoLineLedger` N-to-M aggregation, tolerance & surcharge rules, composite duplicate fingerprinting, BEC bank-change alerts, and `2/10 Net 30` annualized yield ranking.
- **Tech Stack:**
  - **Backend:** FastAPI, SQLAlchemy 2.0, Pydantic v2, SQLite (WAL mode, PostgreSQL-portable), ReportLab, Pillow, `google-genai`.
  - **Frontend:** Next.js 16 App Router, React 19, TypeScript, Tailwind CSS v4, client-side `pdfjs-dist`, direct `EventSource` SSE streaming.

---

## Quickstart

### 1. Environment Setup
Copy `.env.example` to `.env` if you want to customize settings (defaults to `DEMO_MOCK_AI=true` for zero-dependency offline execution):
```bash
cp .env.example .env
```

### 2. One-Command Launch
```bash
chmod +x start.sh
./start.sh
```
- **Frontend UI:** http://localhost:3000
- **Backend API & Swagger:** http://localhost:8000/docs

### 3. Run Automated Verification Tests
```bash
cd backend
./.venv/bin/pytest -c pytest.ini -v tests/
```

---

## 3-Minute Live Hackathon Demo Script

1. **0:00 – 0:30 | Operations Workbench (`/`)**
   - Point out the top **ROI Banner** and green **`SSE Live`** indicator.
   - Click **"Load & Run 5-Scenario Demo Batch"**. Watch the **Live Agent Reasoning Trace** stream SHA-256 hashes, extraction confidences, UOM conversions, and deterministic routing in real time.
2. **0:30 – 1:10 | Messy Reality & Skewed GRN Visual Proof (`/cases/[SC2]`)**
   - Open **Scenario 2 (`INV-2026-202`)**. Show how the bot aligned `"Industrial Hydraulic Valve 2in"` <-> `"2-inch Hyd. Valve Type-A"`, converted `5 boxes x 12 units/box = 60 units`, and projected exact warped bounding boxes onto the skewed mobile-photo GRN JPG.
3. **1:10 – 1:55 | Partial Delivery, Damaged Goods & Closed-Loop Credit Note (`/cases/[SC3]` -> `/inbox`)**
   - Open **Scenario 3 (`INV-2026-303`)**. Click the **`DAMAGED_GOODS_BILLED`** discrepancy card: all 3 panes (`PO [Blue]`, `GRN [Green]`, `Invoice [Red]`) jump & highlight the exact lines (`100` ordered, `70` accepted / `10` damaged / `20` backordered, `100` billed -> `$4,536.00` prevented).
   - Navigate to **Mock Comms Hub (`/inbox`)** and click **"Simulate Vendor Reply (Send Credit Note PDF)"**. A real ReportLab Credit Note PDF (`-$4,536.00`) is generated, ingested, and reconciled—flipping Scenario 3 to **`AUTO_APPROVED`** (`$10,584.00` net payable). Return to the Inspector and toggle **`Invoice | Credit Note`** on Pane 3.
4. **1:55 – 2:25 | Fraud & BEC Shield (`/cases/[SC4]`)**
   - Open **Scenario 4 (`INV-8841A`)**. Show the critical **BEC Bank Account Swap** (`US99-FRAUD-9901-7777` vs Master `US64-MERD-5590-1120`) and **Near-Duplicate Invoice** (`INV-8841` already paid), plus Vendor Risk Scores in `/treasury`.
5. **2:25 – 3:00 | Live NL Policy Re-Evaluation & Treasury (`/policies` -> `/treasury`)**
   - Open **NL Policy Studio (`/policies`)**, select `"Auto-approve freight surcharges under $50 for Tier-1 vendors"`, click **Compile to JSON AST** -> **Save & Activate**, then click **"Re-Evaluate Held Invoices"**.
   - Scenario 5 (`$42` freight surcharge) flips live from `QUARANTINED` to `AUTO_APPROVED` while Scenario 4's fraud hold remains safely blocked. Finish on **Treasury (`/treasury`)** showing `2/10 Net 30` annualized yield rankings (`37.24% APR`) and posted Mock ERP GL entries.
