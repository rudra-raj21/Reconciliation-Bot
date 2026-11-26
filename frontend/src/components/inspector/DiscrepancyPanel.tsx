"use client";

import { useState } from "react";
import {
  AlertOctagon,
  CheckCircle2,
  FileCheck2,
  Mail,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import { api } from "@/lib/api";
import type { CaseDetail, DiscrepancyItem } from "@/lib/types";

interface DiscrepancyPanelProps {
  detail: CaseDetail;
  selectedDiscrepancy: DiscrepancyItem | null;
  onSelectDiscrepancy: (d: DiscrepancyItem) => void;
  onMutated: () => void;
}

export function DiscrepancyPanel({
  detail,
  selectedDiscrepancy,
  onSelectDiscrepancy,
  onMutated,
}: DiscrepancyPanelProps) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const runAction = async (
    label: string,
    fn: () => Promise<unknown>,
    successMsg: string
  ) => {
    setBusy(label);
    setErr(null);
    setMsg(null);
    try {
      await fn();
      setMsg(successMsg);
      onMutated();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Action failed");
    } finally {
      setBusy(null);
    }
  };

  const canSimulateCreditNote =
    detail.status === "DISPUTED" || detail.status === "QUARANTINED";
  const hasFraudBlock = detail.discrepancies.some(
    (d) =>
      d.code === "BEC_BANK_MISMATCH" || d.code === "NEAR_DUPLICATE_INVOICE"
  );

  return (
    <div className="space-y-4 rounded-xl border border-slate-200/80 bg-white p-5 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3.5">
        <div>
          <h3 className="text-sm font-semibold tracking-tight text-slate-900">
            Discrepancy &amp; Exception Controls
          </h3>
          <p className="mt-0.5 text-xs text-slate-500">
            Click a discrepancy card to highlight exact PO, GRN &amp; Invoice regions
          </p>
        </div>
        {detail.gl_entry && (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200/80 bg-emerald-50 px-3 py-1 font-mono text-xs font-semibold text-emerald-700 tabular-nums">
            <FileCheck2 className="h-3.5 w-3.5 text-emerald-600" />
            GL Posted: {detail.gl_entry.journal_number} ($
            {Number(detail.gl_entry.amount).toLocaleString()})
          </span>
        )}
      </div>

      {detail.discrepancies.length === 0 ? (
        <div className="flex items-center gap-2.5 rounded-lg border border-emerald-200/80 bg-emerald-50/70 px-3.5 py-3 text-xs font-medium text-emerald-800">
          <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
          <span>{detail.root_cause_summary}</span>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {detail.discrepancies.map((d, idx) => {
            const active = selectedDiscrepancy === d;
            const isCrit = d.severity === "CRITICAL";
            return (
              <button
                key={`${d.code}-${idx}`}
                onClick={() => onSelectDiscrepancy(d)}
                className={`flex flex-col items-start rounded-xl border p-4 text-left transition-all duration-200 ease-out hover:-translate-y-0.5 active:scale-[0.995] ${
                  active
                    ? "border-blue-500 bg-blue-50/40 ring-2 ring-blue-500/15 shadow-xs"
                    : isCrit
                      ? "border-rose-200/80 bg-rose-50/40 hover:border-rose-300 hover:bg-rose-50/60"
                      : "border-amber-200/80 bg-amber-50/40 hover:border-amber-300 hover:bg-amber-50/60"
                }`}
              >
                <div className="flex w-full items-center justify-between gap-2">
                  <span
                    className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-[10px] font-semibold tracking-wide ${
                      isCrit
                        ? "border-rose-200 bg-rose-100/80 text-rose-700"
                        : "border-amber-200 bg-amber-100/80 text-amber-800"
                    }`}
                  >
                    {isCrit ? (
                      <ShieldAlert className="h-3 w-3 text-rose-600" />
                    ) : (
                      <AlertOctagon className="h-3 w-3 text-amber-600" />
                    )}
                    {d.code}
                  </span>
                  <span className="font-mono text-xs font-semibold text-slate-900 tabular-nums">
                    Impact: ${Number(d.financial_impact).toLocaleString()}
                  </span>
                </div>
                <div className="mt-2 text-xs font-semibold text-slate-900">
                  {d.title}
                </div>
                <p className="mt-1 text-[11px] leading-relaxed text-slate-600">
                  {d.explanation}
                </p>
              </button>
            );
          })}
        </div>
      )}

      {detail.status !== "AUTO_APPROVED" && detail.status !== "REJECTED" && (
        <div className="space-y-3 rounded-xl border border-slate-200/80 bg-slate-50/70 p-4">
          <div className="flex flex-wrap items-center gap-2.5">
            {canSimulateCreditNote && !hasFraudBlock && (
              <button
                onClick={() =>
                  void runAction(
                    "credit",
                    () => api.simulateVendorReply(detail.id),
                    "Credit Note PDF generated, ingested, and case auto-resolved to AUTO_APPROVED!"
                  )
                }
                disabled={busy !== null}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white shadow-xs transition-all duration-200 ease-out hover:bg-emerald-700 active:scale-[0.99] disabled:opacity-50"
              >
                <Mail className="h-3.5 w-3.5" />
                {busy === "credit"
                  ? "Generating Credit Note PDF..."
                  : "Simulate Vendor Reply (Send Credit Note PDF)"}
              </button>
            )}

            <button
              onClick={() =>
                void runAction(
                  "req",
                  () => api.requestCreditNote(detail.id),
                  "Dispute email dispatched to vendor Resolution Inbox."
                )
              }
              disabled={busy !== null}
              className="inline-flex items-center gap-1.5 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs font-semibold text-amber-800 transition-all duration-200 ease-out hover:border-amber-300 hover:bg-amber-100/80 active:scale-[0.99] disabled:opacity-50"
            >
              Request Credit Note
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-0.5">
            <input
              type="text"
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Enter override or rejection reason (min 3 chars)..."
              className="min-w-[240px] flex-1 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 transition-colors focus:border-blue-500 focus:outline-none focus:ring-2 focus:ring-blue-500/15"
            />
            <button
              onClick={() =>
                void runAction(
                  "override",
                  () =>
                    api.overrideCase(
                      detail.id,
                      reason.trim() || "Controller approved exception"
                    ),
                  "Case overridden to AUTO_APPROVED and GL posted."
                )
              }
              disabled={busy !== null}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white shadow-xs transition-all duration-200 ease-out hover:bg-slate-800 active:scale-[0.99] disabled:opacity-50"
            >
              <CheckCircle2 className="h-3.5 w-3.5" />
              Approve Override
            </button>
            <button
              onClick={() =>
                void runAction(
                  "reject",
                  () =>
                    api.rejectCase(
                      detail.id,
                      reason.trim() || "Rejected due to unverified discrepancy"
                    ),
                  "Invoice rejected."
                )
              }
              disabled={busy !== null}
              className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-3.5 py-2 text-xs font-semibold text-white shadow-xs transition-all duration-200 ease-out hover:bg-rose-700 active:scale-[0.99] disabled:opacity-50"
            >
              <XCircle className="h-3.5 w-3.5" />
              Reject Invoice
            </button>
          </div>
        </div>
      )}

      {msg && (
        <div className="rounded-lg border border-emerald-200/80 bg-emerald-50 px-3.5 py-2.5 text-xs font-medium text-emerald-800">
          {msg}
        </div>
      )}
      {err && (
        <div className="rounded-lg border border-rose-200/80 bg-rose-50 px-3.5 py-2.5 text-xs font-medium text-rose-700">
          {err}
        </div>
      )}
    </div>
  );
}
