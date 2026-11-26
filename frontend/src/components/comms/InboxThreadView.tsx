"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowUpRight, CheckCircle2, FileText, Mail, Send } from "lucide-react";
import { API_BASE, api } from "@/lib/api";
import type { InboxMessageItem } from "@/lib/types";

export function InboxThreadView({
  messages,
  onSimulated,
}: {
  messages: InboxMessageItem[];
  onSimulated: () => void;
}) {
  const [busyCaseId, setBusyCaseId] = useState<number | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const simulateReply = async (caseId: number) => {
    setBusyCaseId(caseId);
    setError(null);
    setBanner(null);
    try {
      const res = await api.simulateVendorReply(caseId);
      setBanner(
        `Vendor replied with ${res.credit_note_number} (-$${Number(
          res.credit_amount
        ).toLocaleString()}). Case ${res.case_number} transitioned to ${
          res.status
        } (Net Payable: $${Number(res.net_payable_amount).toLocaleString()}).`
      );
      onSimulated();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Simulation failed");
    } finally {
      setBusyCaseId(null);
    }
  };

  return (
    <div className="space-y-4">
      {banner && (
        <div className="flex items-center gap-2.5 rounded-xl border border-emerald-200/80 bg-emerald-50/80 px-4 py-3 text-xs font-medium text-emerald-800 shadow-xs">
          <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
          <span>{banner}</span>
        </div>
      )}
      {error && (
        <div className="rounded-xl border border-rose-200/80 bg-rose-50/80 px-4 py-3 text-xs font-medium text-rose-700 shadow-xs">
          {error}
        </div>
      )}

      {messages.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-200 bg-white p-12 text-center text-sm text-slate-500 shadow-xs">
          No autonomous vendor or warehouse messages yet. Run the 5-Scenario Demo Batch to trigger Scenario 3&apos;s dispute workflow.
        </div>
      ) : (
        <div className="space-y-3.5">
          {messages.map((m) => {
            const canSimulate =
              m.direction === "OUTBOUND" &&
              m.recipient_type === "VENDOR" &&
              (m.case_status === "DISPUTED" || m.case_status === "QUARANTINED");
            const isInbound = m.direction === "INBOUND";

            return (
              <div
                key={m.id}
                className={`rounded-xl border border-slate-200/80 border-l-4 p-5 shadow-xs transition-all duration-200 ease-out hover:shadow-sm ${
                  isInbound
                    ? "border-l-emerald-500 bg-emerald-50/15"
                    : "border-l-blue-500 bg-white"
                }`}
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[10px] font-semibold tracking-wide ${
                          isInbound
                            ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                            : "border-blue-200 bg-blue-50 text-blue-700"
                        }`}
                      >
                        <Mail className="h-3 w-3" />
                        {m.direction} • {m.recipient_type}
                      </span>
                      <span className="text-sm font-semibold tracking-tight text-slate-900">
                        {m.subject}
                      </span>
                      {m.case_number && (
                        <Link
                          href={`/cases/${m.case_id}`}
                          className="inline-flex items-center gap-0.5 rounded-md border border-slate-200/80 bg-slate-50 px-2 py-0.5 font-mono text-[11px] font-medium text-blue-700 transition-colors hover:border-blue-200 hover:bg-blue-50"
                        >
                          {m.case_number} ({m.case_status})
                          <ArrowUpRight className="h-3 w-3" />
                        </Link>
                      )}
                    </div>
                    <p className="font-mono text-[11px] text-slate-500">
                      {m.recipient_address} <span className="text-slate-300">•</span> Status:{" "}
                      <span className="font-medium text-slate-700">{m.status}</span>
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {m.attachment_document_id && (
                      <a
                        href={`${API_BASE}/api/v1/documents/${m.attachment_document_id}/file`}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-800 transition-all duration-200 ease-out hover:border-emerald-300 hover:bg-emerald-100/80 active:scale-[0.99]"
                      >
                        <FileText className="h-3.5 w-3.5" />
                        View Credit Note PDF
                      </a>
                    )}
                    {canSimulate && (
                      <button
                        onClick={() => void simulateReply(m.case_id)}
                        disabled={busyCaseId === m.case_id}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white shadow-xs transition-all duration-200 ease-out hover:bg-emerald-700 active:scale-[0.99] disabled:opacity-50"
                      >
                        <Send className="h-3.5 w-3.5" />
                        {busyCaseId === m.case_id
                          ? "Generating Credit Note PDF..."
                          : "Simulate Vendor Reply (Send Credit Note PDF)"}
                      </button>
                    )}
                  </div>
                </div>

                <pre className="mt-3.5 whitespace-pre-wrap rounded-xl border border-slate-200/70 bg-slate-50/70 p-4 font-sans text-xs leading-relaxed text-slate-700">
                  {m.body}
                </pre>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
