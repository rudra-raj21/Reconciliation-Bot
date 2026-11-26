"use client";

import Link from "next/link";
import { ChevronRight } from "lucide-react";
import type { CaseSummary } from "@/lib/types";

export function statusBadge(status: string) {
  switch (status) {
    case "AUTO_APPROVED":
    case "RESOLVED":
      return {
        cls: "bg-emerald-50/90 text-emerald-700 border-emerald-200/80",
        dotCls: "bg-emerald-500",
      };
    case "DISPUTED":
    case "INVESTIGATING":
      return {
        cls: "bg-amber-50/90 text-amber-700 border-amber-200/80",
        dotCls: "bg-amber-500",
      };
    case "QUARANTINED":
    case "REJECTED":
      return {
        cls: "bg-rose-50/90 text-rose-700 border-rose-200/80",
        dotCls: "bg-rose-500",
      };
    default:
      return {
        cls: "bg-slate-100/90 text-slate-700 border-slate-200/80",
        dotCls: "bg-slate-500",
      };
  }
}

function money(v: string) {
  return Number(v || "0").toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
  });
}

export function CasesTable({ cases }: { cases: CaseSummary[] }) {
  return (
    <div className="overflow-hidden rounded-xl border border-slate-200/80 bg-white shadow-[0_1px_3px_rgba(15,23,42,0.03),0_1px_2px_rgba(15,23,42,0.02)]">
      <div className="flex items-center justify-between border-b border-slate-200/80 px-5 py-3.5">
        <div>
          <h3 className="font-display text-sm font-semibold tracking-tight text-slate-900">
            Reconciliation Queue{" "}
            <span className="ml-1 font-mono text-xs font-medium text-slate-400 tabular-nums">
              ({cases.length})
            </span>
          </h3>
          <p className="text-xs text-slate-500">
            Click any case to open the 3-pane Split-Screen Visual Evidence Inspector
          </p>
        </div>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="sticky top-0 border-b border-slate-200/80 bg-slate-50/90 text-[11px] font-semibold uppercase tracking-wider text-slate-500 backdrop-blur-xs">
            <tr>
              <th className="px-4 py-3">Case / Invoice</th>
              <th className="px-4 py-3">Vendor &amp; Risk</th>
              <th className="px-4 py-3">Status</th>
              <th className="px-4 py-3 text-right">Billed</th>
              <th className="px-4 py-3 text-right">Net Payable</th>
              <th className="px-4 py-3">Root Cause / Findings</th>
              <th className="px-4 py-3 text-right">Inspect</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {cases.length === 0 ? (
              <tr>
                <td colSpan={7} className="px-4 py-12 text-center text-slate-400">
                  No reconciliation cases yet. Click{" "}
                  <strong className="font-semibold text-slate-600">
                    Load &amp; Run 5-Scenario Demo Batch
                  </strong>{" "}
                  above or upload documents.
                </td>
              </tr>
            ) : (
              cases.map((c) => {
                const badge = statusBadge(c.status);
                const riskNum = Number(c.vendor_risk_score || "0");
                return (
                  <tr
                    key={c.id}
                    className="group transition-colors duration-150 hover:bg-slate-50/90"
                  >
                    <td className="px-4 py-3.5">
                      <div className="font-mono font-semibold text-slate-900 tabular-nums">
                        {c.invoice_number || c.case_number}
                      </div>
                      <div className="mt-0.5 font-mono text-[11px] text-slate-500 tabular-nums">
                        PO: {c.po_number || "Unlinked"} •{" "}
                        <span className="font-sans">{c.linking_method}</span>
                      </div>
                    </td>
                    <td className="px-4 py-3.5">
                      <div className="font-medium text-slate-800">
                        {c.vendor_name}
                      </div>
                      <div className="mt-1 flex items-center gap-1.5">
                        <span className="rounded-md border border-slate-200/80 bg-slate-50 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600">
                          {c.vendor_tier}
                        </span>
                        <span
                          className={`rounded-md border px-1.5 py-0.5 font-mono text-[10px] font-semibold tabular-nums ${
                            riskNum >= 20
                              ? "border-rose-200/80 bg-rose-50/90 text-rose-700"
                              : riskNum >= 10
                                ? "border-amber-200/80 bg-amber-50/90 text-amber-700"
                                : "border-emerald-200/80 bg-emerald-50/90 text-emerald-700"
                          }`}
                        >
                          Risk {riskNum.toFixed(0)}%
                        </span>
                      </div>
                    </td>
                    <td className="px-4 py-3.5">
                      <span
                        className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${badge.cls}`}
                      >
                        <span
                          className={`h-1.5 w-1.5 rounded-full ${badge.dotCls}`}
                        />
                        {c.status}
                      </span>
                    </td>
                    <td className="px-4 py-3.5 text-right font-mono text-slate-600 tabular-nums">
                      {money(c.original_billed_total)}
                    </td>
                    <td className="px-4 py-3.5 text-right font-mono font-semibold text-slate-900 tabular-nums">
                      {money(c.net_payable_amount)}
                    </td>
                    <td className="max-w-xs px-4 py-3.5">
                      <p className="line-clamp-2 text-[11px] leading-relaxed text-slate-600">
                        {c.root_cause_summary}
                      </p>
                    </td>
                    <td className="px-4 py-3.5 text-right">
                      <Link
                        href={`/cases/${c.id}`}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] font-semibold text-slate-800 shadow-2xs transition-all duration-200 ease-out hover:border-blue-600 hover:bg-blue-600 hover:text-white active:scale-[0.99]"
                      >
                        Inspect
                        <ChevronRight className="h-3.5 w-3.5 transition-transform duration-200 group-hover:translate-x-0.5" />
                      </Link>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
