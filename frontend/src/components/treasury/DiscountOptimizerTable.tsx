"use client";

import Link from "next/link";
import type { DiscountQueueItem } from "@/lib/types";

export function DiscountOptimizerTable({
  items,
}: {
  items: DiscountQueueItem[];
}) {
  return (
    <div className="overflow-hidden rounded-xl border border-slate-200/80 bg-white shadow-xs">
      <div className="border-b border-slate-100 px-5 py-4">
        <h3 className="text-sm font-semibold tracking-tight text-slate-900">
          Early-Payment Discount Optimizer (Ranked by Annualized Yield %)
        </h3>
        <p className="mt-0.5 text-xs text-slate-500">
          Verified AUTO_APPROVED invoices with terms like 2/10 Net 30 prioritized for cash capture
        </p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="sticky top-0 border-b border-slate-200/80 bg-slate-50/90 text-[11px] font-medium uppercase tracking-wider text-slate-500">
            <tr>
              <th className="px-4 py-3">Invoice</th>
              <th className="px-4 py-3">Vendor</th>
              <th className="px-4 py-3">Terms</th>
              <th className="px-4 py-3 text-right">Net Payable</th>
              <th className="px-4 py-3 text-right">Discount Savings</th>
              <th className="px-4 py-3 text-right">Annualized Yield</th>
              <th className="px-4 py-3 text-right">Deadline</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {items.length === 0 ? (
              <tr>
                <td colSpan={7} className="px-4 py-10 text-center text-slate-400">
                  No early-payment discount opportunities queued yet.
                </td>
              </tr>
            ) : (
              items.map((it) => (
                <tr
                  key={it.case_id}
                  className="transition-colors duration-150 hover:bg-slate-50/80"
                >
                  <td className="px-4 py-3.5 font-mono font-semibold text-blue-600">
                    <Link href={`/cases/${it.case_id}`} className="hover:underline">
                      {it.invoice_number}
                    </Link>
                  </td>
                  <td className="px-4 py-3.5 font-medium text-slate-800">
                    {it.vendor_name}
                  </td>
                  <td className="px-4 py-3.5 font-mono text-slate-600">
                    {it.payment_terms}
                  </td>
                  <td className="px-4 py-3.5 text-right font-mono text-slate-900 tabular-nums">
                    ${Number(it.net_payable).toLocaleString()}
                  </td>
                  <td className="px-4 py-3.5 text-right font-mono font-semibold text-emerald-700 tabular-nums">
                    +${Number(it.discount_amount).toLocaleString()}
                  </td>
                  <td className="px-4 py-3.5 text-right tabular-nums">
                    <span className="inline-flex items-center rounded-full border border-emerald-200/80 bg-emerald-50 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-emerald-700">
                      {it.annualized_yield_pct}% APR
                    </span>
                  </td>
                  <td className="px-4 py-3.5 text-right font-mono text-[11px] text-slate-600 tabular-nums">
                    {it.discount_deadline}{" "}
                    {it.days_remaining !== null && `(${it.days_remaining}d)`}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
