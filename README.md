
TEAM CAMINOS
# Autonomous Three-Way Invoice, PO & GRN Reconciliation Bot

A hybrid AI + deterministic Accounts Payable (AP) verification platform that ingests unstructured Purchase Orders (POs), mobile-photo Goods Receipt Notes (GRNs), Vendor Invoices, and Credit Notes, aligns line items semantically, enforces exact Python `Decimal` arithmetic and N-to-M PO ledger controls, blocks BEC fraud & near-duplicates, compiles plain-English finance policies, and resolves vendor disputes end-to-end.

---

## Core Architecture

- **Hybrid AI + Deterministic Boundary:**
  - **AI Layer (`gemini-3.8-flash` via `google-genai` or `DEMO_MOCK_AI=true`):** Multimodal PDF/image extraction with normalized `[0.0, 1.0]` bounding boxes, semantic SKU/description alignment, UOM pack-factor extraction, and natural-language policy compilation.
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

