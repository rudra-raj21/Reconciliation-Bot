"use client";

import { useCallback, useEffect, useState } from "react";
import { DiscountOptimizerTable } from "@/components/treasury/DiscountOptimizerTable";
import { api } from "@/lib/api";
import { useLiveStream } from "@/lib/sse";
import type { DiscountQueueItem, GlEntryItem, VendorRiskItem } from "@/lib/types";

export default function TreasuryPage() {
  const [discounts, setDiscounts] = useState<DiscountQueueItem[]>([]);
  const [vendors, setVendors] = useState<VendorRiskItem[]>([]);
  const [glEntries, setGlEntries] = useState<GlEntryItem[]>([]);
  const { lastUpdateTick } = useLiveStream();

  const load = useCallback(async () => {
    try {
      const [d, v, g] = await Promise.all([
        api.getDiscountOptimizer(),
        api.listVendors(),
        api.listGlEntries(),
      ]);
      setDiscounts(d.items);
      setVendors(v.vendors);
      setGlEntries(g.entries);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, lastUpdateTick]);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-lg font-semibold tracking-tight text-slate-900">
          Treasury Cash-Flow Optimizer, Vendor Risk &amp; ERP General Ledger
        </h1>
        <p className="mt-0.5 text-xs text-slate-500">
          Real-time discount capture queue, Vendor Master BEC protection baselines, and posted GL journal entries.
        </p>
      </div>

      <DiscountOptimizerTable items={discounts} />

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Vendor Master & Risk Table */}
        <div className="overflow-hidden rounded-xl border border-slate-200/80 bg-white shadow-xs">
          <div className="border-b border-slate-100 px-5 py-4">
            <h3 className="text-sm font-semibold tracking-tight text-slate-900">
              Vendor Master Record &amp; Risk Shield
            </h3>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200/80 bg-slate-50/90 text-[11px] font-medium uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="px-4 py-3">Vendor</th>
                  <th className="px-4 py-3">Tier</th>
                  <th className="px-4 py-3">Verified Bank</th>
                  <th className="px-4 py-3 text-right">Risk Score</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {vendors.map((v) => {
                  const scorePct = Math.min(100, Math.max(0, Number(v.risk_score) || 0));
                  const barColor =
                    v.risk_tier === "HIGH"
                      ? "bg-rose-500"
                      : v.risk_tier === "MEDIUM"
                        ? "bg-amber-500"
                        : "bg-emerald-500";
                  const pillCls =
                    v.risk_tier === "HIGH"
                      ? "border-rose-200 bg-rose-50 text-rose-700"
                      : v.risk_tier === "MEDIUM"
                        ? "border-amber-200 bg-amber-50 text-amber-800"
                        : "border-emerald-200 bg-emerald-50 text-emerald-700";

                  return (
                    <tr
                      key={v.id}
                      className="transition-colors duration-150 hover:bg-slate-50/80"
                    >
                      <td className="px-4 py-3">
                        <div className="font-semibold text-slate-900">{v.name}</div>
                        <div className="text-[11px] text-slate-500 tabular-nums">
                          {v.historical_discrepancy_count}/{v.historical_invoice_count} historical discrepancies
                        </div>
                      </td>
                      <td className="px-4 py-3 font-medium text-slate-700">{v.tier}</td>
                      <td className="px-4 py-3 font-mono text-[11px] text-slate-600 tabular-nums">
                        {v.bank_account_number}
                      </td>
                      <td className="px-4 py-3 text-right tabular-nums">
                        <div className="inline-flex flex-col items-end gap-1.5">
                          <span
                            className={`rounded-full border px-2 py-0.5 font-mono text-[10px] font-semibold ${pillCls}`}
                          >
                            {v.risk_score}% ({v.risk_tier})
                          </span>
                          <div className="h-1.5 w-20 overflow-hidden rounded-full bg-slate-100">
                            <div
                              className={`h-full rounded-full ${barColor}`}
                              style={{ width: `${Math.max(6, scorePct)}%` }}
                            />
                          </div>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        {/* ERP General Ledger Entries */}
        <div className="overflow-hidden rounded-xl border border-slate-200/80 bg-white shadow-xs">
          <div className="border-b border-slate-100 px-5 py-4">
            <h3 className="text-sm font-semibold tracking-tight text-slate-900">
              ERP General Ledger Postings ({glEntries.length})
            </h3>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200/80 bg-slate-50/90 text-[11px] font-medium uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="px-4 py-3">Journal #</th>
                  <th className="px-4 py-3">Debit / Credit</th>
                  <th className="px-4 py-3 text-right">Amount</th>
                  <th className="px-4 py-3 text-right">Discount</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {glEntries.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="px-4 py-10 text-center text-slate-400">
                      No GL entries posted yet.
                    </td>
                  </tr>
                ) : (
                  glEntries.map((gl) => (
                    <tr
                      key={gl.id}
                      className="transition-colors duration-150 hover:bg-slate-50/80"
                    >
                      <td className="px-4 py-3 font-mono font-semibold text-slate-900">
                        {gl.journal_number}
                      </td>
                      <td className="px-4 py-3 text-[11px] text-slate-600">
                        Dr {gl.debit_account} / Cr {gl.credit_account}
                      </td>
                      <td className="px-4 py-3 text-right font-mono font-semibold text-slate-900 tabular-nums">
                        ${Number(gl.amount).toLocaleString()}
                      </td>
                      <td className="px-4 py-3 text-right font-mono font-medium text-emerald-700 tabular-nums">
                        ${Number(gl.discount_captured).toLocaleString()}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
