"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import {
  ArrowRight,
  Camera,
  CheckCircle2,
  Minus,
  PackageCheck,
  Plus,
  ShieldAlert,
} from "lucide-react";
import { api } from "@/lib/api";
import type { WarehouseMagicContext } from "@/lib/types";

interface LineInputState {
  line_id: number;
  sku: string | null;
  description: string;
  ordered_qty: number;
  accepted_qty: number;
  rejected_qty: number;
  rejection_reason: string;
  uom: string;
}

const REJECTION_REASONS = [
  "",
  "Damaged in transit",
  "Short-shipped by carrier",
  "Failed QA inspection",
  "Wrong SKU delivered",
];

export default function WarehouseConfirmPortalPage() {
  const params = useParams<{ token: string }>();
  const token = params.token;
  const [ctx, setCtx] = useState<WarehouseMagicContext | null>(null);
  const [lines, setLines] = useState<LineInputState[]>([]);
  const [inspectorName, setInspectorName] = useState("Dock Lead");
  const [notes, setNotes] = useState("");
  const [slipFile, setSlipFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [result, setResult] = useState<{
    case_id: number;
    case_number: string;
    status: string;
    grn_number: string;
    net_payable_amount: string;
  } | null>(null);

  useEffect(() => {
    if (!token) return;
    api
      .getWarehouseMagic(token)
      .then((data) => {
        setCtx(data);
        setLines(
          data.lines.map((ln) => {
            const ord = Number(ln.ordered_qty) || 0;
            return {
              line_id: ln.line_id,
              sku: ln.sku,
              description: ln.description,
              ordered_qty: ord,
              accepted_qty: ord,
              rejected_qty: 0,
              rejection_reason: "",
              uom: ln.uom,
            };
          })
        );
      })
      .catch((e) => {
        setErr(e instanceof Error ? e.message : "Invalid or expired confirmation link.");
      });
  }, [token]);

  const updateLine = (idx: number, patch: Partial<LineInputState>) => {
    setLines((prev) => prev.map((ln, i) => (i === idx ? { ...ln, ...patch } : ln)));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token) return;
    setBusy(true);
    setErr(null);
    try {
      const res = await api.submitWarehouseMagic(token, {
        inspector_name: inspectorName.trim() || "Receiving Inspector",
        notes: notes.trim() || undefined,
        lines: lines.map((ln) => ({
          line_id: ln.line_id,
          sku: ln.sku,
          description: ln.description,
          accepted_qty: ln.accepted_qty,
          rejected_qty: ln.rejected_qty,
          rejection_reason: ln.rejection_reason || undefined,
          uom: ln.uom,
        })),
        delivery_slip: slipFile,
      });
      setResult(res);
    } catch (error) {
      setErr(error instanceof Error ? error.message : "Submission failed");
    } finally {
      setBusy(false);
    }
  };

  if (err && !ctx) {
    return (
      <div className="mx-auto max-w-lg rounded-2xl border border-rose-200 bg-white p-8 text-center shadow-xs">
        <ShieldAlert className="mx-auto h-8 w-8 text-rose-600" />
        <h1 className="mt-3 text-base font-semibold text-slate-900">
          Warehouse Magic Link Unavailable
        </h1>
        <p className="mt-1 text-xs text-slate-600">{err}</p>
      </div>
    );
  }

  if (!ctx) {
    return (
      <div className="mx-auto max-w-lg rounded-2xl border border-slate-200/80 bg-white p-10 text-center text-sm text-slate-500 shadow-xs">
        Loading Warehouse Dock Portal...
      </div>
    );
  }

  if (result || ctx.already_used) {
    return (
      <div className="mx-auto max-w-lg rounded-2xl border border-emerald-200/80 bg-white p-6 shadow-xs space-y-4">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-50 text-emerald-600 ring-1 ring-emerald-200">
            <CheckCircle2 className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-base font-semibold text-slate-900">
              Warehouse Receipt Confirmed (GRN Created)
            </h1>
            <p className="text-xs text-slate-500">
              {ctx.po_number} • {ctx.vendor_name}
            </p>
          </div>
        </div>

        {result ? (
          <div className="rounded-xl border border-slate-200/80 bg-slate-50/70 p-4 text-xs space-y-1.5 tabular-nums">
            <div className="flex justify-between">
              <span className="text-slate-500">Generated GRN</span>
              <span className="font-mono font-semibold text-slate-900">{result.grn_number}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-500">Case Status</span>
              <span className="font-mono font-semibold text-emerald-700">{result.status}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-500">Updated Net Payable</span>
              <span className="font-mono font-bold text-slate-900">
                ${Number(result.net_payable_amount).toLocaleString()}
              </span>
            </div>
          </div>
        ) : (
          <p className="text-xs text-slate-600">
            This Goods Receipt confirmation link has already been submitted and reconciled.
          </p>
        )}

        <div className="flex flex-wrap gap-2">
          <Link
            href={`/cases/${result?.case_id || ctx.case_id}`}
            className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2.5 text-xs font-semibold text-white hover:bg-slate-800"
          >
            Open Case Inspector
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
          <Link
            href="/inbox"
            className="inline-flex items-center justify-center rounded-xl border border-slate-200 px-4 py-2.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            Resolution Center
          </Link>
        </div>
      </div>
    );
  }

  return (
    <form
      onSubmit={(e) => void handleSubmit(e)}
      className="mx-auto max-w-lg space-y-4 pb-8"
    >
      {/* Header Card */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-5 shadow-xs">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-blue-600 ring-1 ring-blue-200/70">
            <PackageCheck className="h-5 w-5" />
          </div>
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-wider text-blue-600">
              Zero-Login Dock Portal
            </div>
            <h1 className="text-base font-bold tracking-tight text-slate-900">
              Confirm Delivery: {ctx.po_number}
            </h1>
            <p className="text-xs text-slate-500">
              {ctx.vendor_name} • Invoice {ctx.invoice_number}
            </p>
          </div>
        </div>
      </div>

      {err && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-medium text-rose-700">
          {err}
        </div>
      )}

      {/* Line Items Stepper Cards */}
      <div className="space-y-3">
        {lines.map((ln, idx) => (
          <div
            key={`${ln.line_id}-${idx}`}
            className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-xs space-y-3"
          >
            <div className="flex items-start justify-between gap-2">
              <div>
                <div className="font-mono text-[11px] font-semibold text-blue-700">
                  {ln.sku || `LINE-${idx + 1}`}
                </div>
                <div className="text-sm font-semibold text-slate-900">
                  {ln.description}
                </div>
              </div>
              <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-slate-700 tabular-nums">
                PO: {ln.ordered_qty} {ln.uom}
              </span>
            </div>

            <div className="grid grid-cols-2 gap-3">
              {/* Accepted Qty Stepper */}
              <div>
                <label className="mb-1 block text-[11px] font-semibold text-emerald-700">
                  Accepted Qty
                </label>
                <div className="flex items-center rounded-xl border border-slate-200 bg-slate-50/50">
                  <button
                    type="button"
                    onClick={() =>
                      updateLine(idx, {
                        accepted_qty: Math.max(0, ln.accepted_qty - 1),
                      })
                    }
                    className="flex h-11 w-11 items-center justify-center text-slate-600 active:scale-95"
                  >
                    <Minus className="h-4 w-4" />
                  </button>
                  <input
                    type="number"
                    min={0}
                    step="any"
                    value={ln.accepted_qty}
                    onChange={(e) =>
                      updateLine(idx, {
                        accepted_qty: Math.max(0, Number(e.target.value) || 0),
                      })
                    }
                    className="h-11 w-full bg-transparent text-center font-mono text-sm font-bold text-slate-900 tabular-nums focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() =>
                      updateLine(idx, { accepted_qty: ln.accepted_qty + 1 })
                    }
                    className="flex h-11 w-11 items-center justify-center text-slate-600 active:scale-95"
                  >
                    <Plus className="h-4 w-4" />
                  </button>
                </div>
              </div>

              {/* Rejected Qty Stepper */}
              <div>
                <label className="mb-1 block text-[11px] font-semibold text-rose-700">
                  Rejected Qty
                </label>
                <div className="flex items-center rounded-xl border border-slate-200 bg-slate-50/50">
                  <button
                    type="button"
                    onClick={() =>
                      updateLine(idx, {
                        rejected_qty: Math.max(0, ln.rejected_qty - 1),
                      })
                    }
                    className="flex h-11 w-11 items-center justify-center text-slate-600 active:scale-95"
                  >
                    <Minus className="h-4 w-4" />
                  </button>
                  <input
                    type="number"
                    min={0}
                    step="any"
                    value={ln.rejected_qty}
                    onChange={(e) =>
                      updateLine(idx, {
                        rejected_qty: Math.max(0, Number(e.target.value) || 0),
                      })
                    }
                    className="h-11 w-full bg-transparent text-center font-mono text-sm font-bold text-slate-900 tabular-nums focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() =>
                      updateLine(idx, { rejected_qty: ln.rejected_qty + 1 })
                    }
                    className="flex h-11 w-11 items-center justify-center text-slate-600 active:scale-95"
                  >
                    <Plus className="h-4 w-4" />
                  </button>
                </div>
              </div>
            </div>

            {ln.rejected_qty > 0 && (
              <div>
                <label className="mb-1 block text-[11px] font-semibold text-slate-700">
                  Rejection Reason
                </label>
                <select
                  value={ln.rejection_reason}
                  onChange={(e) =>
                    updateLine(idx, { rejection_reason: e.target.value })
                  }
                  className="h-10 w-full rounded-xl border border-slate-200 bg-white px-3 text-xs text-slate-800 focus:border-blue-500 focus:outline-none"
                >
                  {REJECTION_REASONS.map((r) => (
                    <option key={r || "none"} value={r}>
                      {r || "Select rejection reason..."}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>
        ))}
      </div>

      {/* Inspector + Delivery Slip Upload */}
      <div className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-xs space-y-3">
        <div>
          <label className="mb-1 block text-xs font-semibold text-slate-700">
            Receiving Inspector Name
          </label>
          <input
            type="text"
            value={inspectorName}
            onChange={(e) => setInspectorName(e.target.value)}
            required
            className="h-10 w-full rounded-xl border border-slate-200 px-3 text-xs text-slate-900 focus:border-blue-500 focus:outline-none"
          />
        </div>
        <div>
          <label className="mb-1 block text-xs font-semibold text-slate-700">
            Notes (Optional)
          </label>
          <input
            type="text"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Dock bay, condition, pallet count..."
            className="h-10 w-full rounded-xl border border-slate-200 px-3 text-xs text-slate-900 focus:border-blue-500 focus:outline-none"
          />
        </div>
        <label className="flex min-h-[48px] cursor-pointer items-center justify-center gap-2 rounded-xl border border-dashed border-slate-300 bg-slate-50/70 px-4 py-3 text-xs font-semibold text-slate-700 hover:border-blue-400 hover:bg-blue-50/40">
          <Camera className="h-4 w-4 text-blue-600" />
          <span>{slipFile ? slipFile.name : "Upload Delivery-Slip Photo / PDF (Optional)"}</span>
          <input
            type="file"
            accept="image/*,.pdf"
            className="hidden"
            onChange={(e) => setSlipFile(e.target.files?.[0] || null)}
          />
        </label>
      </div>

      <button
        type="submit"
        disabled={busy || lines.length === 0}
        className="flex h-12 w-full items-center justify-center gap-2 rounded-xl bg-emerald-600 px-5 text-sm font-semibold text-white shadow-sm transition-all duration-200 ease-out hover:bg-emerald-700 active:scale-[0.99] disabled:opacity-50"
      >
        <PackageCheck className="h-4 w-4" />
        {busy
          ? "Creating GRN & Reconciling..."
          : "Submit Warehouse Receipt (Create GRN)"}
      </button>
    </form>
  );
}
