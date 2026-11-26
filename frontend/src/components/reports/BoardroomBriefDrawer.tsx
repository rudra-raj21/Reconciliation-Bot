"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  ArrowUpRight,
  Check,
  Copy,
  Download,
  FileCode2,
  FileSpreadsheet,
  FileText,
  Mail,
  ShieldAlert,
  ShieldCheck,
  X,
} from "lucide-react";
import { API_BASE, api } from "@/lib/api";
import type { BoardroomBriefPayload } from "@/lib/types";

function fmtMoney(v: string | undefined) {
  return Number(v || "0").toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 2,
  });
}

export function BoardroomBriefDrawer({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const [brief, setBrief] = useState<BoardroomBriefPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [viewMode, setViewMode] = useState<"FORMATTED" | "MARKDOWN">("FORMATTED");
  const [copied, setCopied] = useState(false);
  const [emailInput, setEmailInput] = useState("");
  const [sendingEmail, setSendingEmail] = useState(false);
  const [emailStatus, setEmailStatus] = useState<{ ok: boolean; text: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    setErr(null);
    setEmailStatus(null);
    Promise.all([
      api.getBoardroomBrief(),
      api.getCommsSettings().catch(() => null),
    ])
      .then(([data, settings]) => {
        setBrief(data);
        if (settings?.sandbox_recipient_email) {
          setEmailInput((prev) => prev || settings.sandbox_recipient_email);
        }
      })
      .catch((e) => {
        setErr(e instanceof Error ? e.message : "Failed to compile Boardroom Brief");
      })
      .finally(() => setLoading(false));
  }, [open]);

  if (!open) return null;

  const copyMarkdown = async () => {
    if (!brief) return;
    await navigator.clipboard.writeText(brief.markdown);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const handleSendEmail = async () => {
    setSendingEmail(true);
    setEmailStatus(null);
    try {
      const res = await api.emailBoardroomBrief(emailInput.trim() || undefined);
      if (res.ok) {
        setEmailStatus({ ok: true, text: res.message || "Executive brief emailed." });
      } else {
        setEmailStatus({ ok: false, text: res.error || "Email dispatch failed." });
      }
    } catch (e) {
      setEmailStatus({
        ok: false,
        text: e instanceof Error ? e.message : "Email dispatch failed.",
      });
    } finally {
      setSendingEmail(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-950/55 backdrop-blur-xs">
      <div className="flex h-full w-full max-w-4xl flex-col border-l border-slate-200 bg-slate-50 text-slate-900 shadow-2xl">
        {/* Drawer Header */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white px-6 py-4">
          <div>
            <div className="flex items-center gap-2">
              <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[10px] font-semibold text-emerald-700">
                <ShieldCheck className="h-3 w-3" />
                SHA-256 Verified Brief
              </span>
              <h2 className="font-display text-base font-bold tracking-tight text-slate-900">
                Executive Boardroom Brief
              </h2>
            </div>
            {brief && (
              <p className="mt-1 font-mono text-[11px] text-slate-500">
                Run Seal: {brief.metrics.run_integrity_sha256.slice(0, 24)}... •{" "}
                {brief.metrics.generated_at_utc}
              </p>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-0.5">
              <button
                onClick={() => setViewMode("FORMATTED")}
                className={`rounded-md px-2.5 py-1 text-xs font-medium ${
                  viewMode === "FORMATTED"
                    ? "bg-white text-slate-900 shadow-2xs font-semibold"
                    : "text-slate-600"
                }`}
              >
                Executive View
              </button>
              <button
                onClick={() => setViewMode("MARKDOWN")}
                className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium ${
                  viewMode === "MARKDOWN"
                    ? "bg-white text-slate-900 shadow-2xs font-semibold"
                    : "text-slate-600"
                }`}
              >
                <FileCode2 className="h-3 w-3" />
                Raw Markdown
              </button>
            </div>

            <button
              onClick={() => void copyMarkdown()}
              disabled={!brief}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              {copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
              {copied ? "Copied MD" : "Copy Markdown"}
            </button>

            <button
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              aria-label="Close Boardroom Brief drawer"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Download & Email Action Strip */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200/80 bg-white/80 px-6 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <a
              href={`${API_BASE}/api/v1/reports/boardroom-brief?format=pdf`}
              className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
            >
              <Download className="h-3.5 w-3.5" />
              Executive PDF
            </a>
            <a
              href={`${API_BASE}/api/v1/reports/boardroom-brief?format=md`}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              <FileText className="h-3.5 w-3.5 text-blue-600" />
              Markdown (.md)
            </a>
            <a
              href={`${API_BASE}/api/v1/reports/boardroom-brief?format=csv`}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              <FileSpreadsheet className="h-3.5 w-3.5 text-emerald-600" />
              Audit CSV (.csv)
            </a>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <input
              type="email"
              value={emailInput}
              onChange={(e) => setEmailInput(e.target.value)}
              placeholder="Recipient or Sandbox email..."
              className="w-52 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs focus:border-blue-500 focus:outline-none"
            />
            <button
              onClick={() => void handleSendEmail()}
              disabled={sendingEmail}
              className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
            >
              <Mail className="h-3.5 w-3.5" />
              {sendingEmail ? "Sending..." : "Send Brief via Email"}
            </button>
          </div>
        </div>

        {emailStatus && (
          <div
            className={`mx-6 mt-3 rounded-xl border px-3.5 py-2.5 text-xs font-medium ${
              emailStatus.ok
                ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                : "border-rose-200 bg-rose-50 text-rose-700"
            }`}
          >
            {emailStatus.text}
          </div>
        )}

        {/* Drawer Body */}
        <div className="flex-1 overflow-y-auto p-6 space-y-6">
          {loading ? (
            <div className="rounded-xl border border-slate-200 bg-white p-12 text-center text-xs text-slate-500">
              Compiling cryptographic citations and visual bounding-box crops...
            </div>
          ) : err ? (
            <div className="rounded-xl border border-rose-200 bg-rose-50 p-6 text-xs font-medium text-rose-700">
              {err}
            </div>
          ) : brief && viewMode === "MARKDOWN" ? (
            <pre className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900 p-5 font-mono text-[11px] leading-relaxed text-slate-100">
              {brief.markdown}
            </pre>
          ) : brief ? (
            <>
              {/* Executive KPI Grid */}
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-xl border border-slate-200/80 bg-white p-3.5 shadow-2xs">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Total Billed / Net
                  </div>
                  <div className="mt-1 font-mono text-sm font-bold text-slate-900 tabular-nums">
                    {fmtMoney(brief.metrics.total_billed_value_dec)}
                  </div>
                  <div className="font-mono text-[11px] text-slate-500 tabular-nums">
                    Net: {fmtMoney(brief.metrics.total_net_payable_dec)}
                  </div>
                </div>
                <div className="rounded-xl border border-slate-200/80 bg-white p-3.5 shadow-2xs">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Touchless Rate
                  </div>
                  <div className="mt-1 font-mono text-sm font-bold text-blue-700 tabular-nums">
                    {brief.metrics.touchless_rate_pct}%
                  </div>
                  <div className="font-mono text-[11px] text-slate-500 tabular-nums">
                    {brief.metrics.auto_approved_count}/{brief.metrics.total_cases_processed} Auto-Approved
                  </div>
                </div>
                <div className="rounded-xl border border-slate-200/80 bg-white p-3.5 shadow-2xs">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Overbill &amp; Fraud Stopped
                  </div>
                  <div className="mt-1 font-mono text-sm font-bold text-rose-700 tabular-nums">
                    {fmtMoney(
                      String(
                        Number(brief.metrics.overbilling_prevented_dec) +
                          Number(brief.metrics.fraud_prevented_dec)
                      )
                    )}
                  </div>
                  <div className="font-mono text-[11px] text-slate-500 tabular-nums">
                    Exposure: {fmtMoney(brief.metrics.total_risk_exposure_dec)}
                  </div>
                </div>
                <div className="rounded-xl border border-slate-200/80 bg-white p-3.5 shadow-2xs">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Early Discounts
                  </div>
                  <div className="mt-1 font-mono text-sm font-bold text-emerald-700 tabular-nums">
                    {fmtMoney(brief.metrics.early_discounts_captured_dec)}
                  </div>
                  <div className="font-mono text-[11px] text-amber-700 tabular-nums">
                    At Risk: {fmtMoney(brief.metrics.early_discounts_at_risk_dec)}
                  </div>
                </div>
              </div>

              {/* Top 3 Urgent Exceptions */}
              <div className="space-y-3">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Top 3 Urgent Exceptions (Ranked by Severity, Exposure &amp; Deadline)
                </h3>
                {brief.top_3_urgent_exceptions.length === 0 ? (
                  <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-6 text-center text-xs font-medium text-emerald-800">
                    Zero exceptions remaining — all active cases auto-approved cleanly.
                  </div>
                ) : (
                  brief.top_3_urgent_exceptions.map((item) => (
                    <div
                      key={item.case_id}
                      className="overflow-hidden rounded-xl border border-slate-200/80 bg-white shadow-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 bg-slate-50/70 px-4 py-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[10px] font-bold ${
                              item.severity === "CRITICAL" || item.severity === "HIGH"
                                ? "border-rose-200 bg-rose-50 text-rose-700"
                                : "border-amber-200 bg-amber-50 text-amber-800"
                            }`}
                          >
                            <ShieldAlert className="h-3 w-3" />
                            #{item.urgency_rank} {item.severity}
                          </span>
                          <span className="font-mono text-xs font-bold text-slate-900">
                            {item.case_number}
                          </span>
                          <span className="text-xs font-medium text-slate-600">
                            {item.vendor_name}
                          </span>
                        </div>
                        <div className="flex items-center gap-3">
                          <span className="font-mono text-xs font-bold text-rose-700 tabular-nums">
                            Impact: {fmtMoney(item.financial_impact)}
                          </span>
                          <Link
                            href={`/cases/${item.case_id}?discrepancy=0`}
                            onClick={onClose}
                            className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-slate-800"
                          >
                            Inspect
                            <ArrowUpRight className="h-3 w-3" />
                          </Link>
                        </div>
                      </div>

                      <div className="grid grid-cols-1 gap-4 p-4 md:grid-cols-12">
                        <div className="space-y-2 md:col-span-7 text-xs">
                          <div className="rounded-lg border border-slate-200/70 bg-slate-50/70 px-3 py-2 font-medium text-slate-800">
                            {item.recommended_action}
                          </div>
                          <div className="space-y-1.5 text-[11px]">
                            <div>
                              <span className="font-semibold text-slate-500">Line / Clause: </span>
                              <span className="font-mono text-slate-800">
                                {item.citations.line_or_clause_citation}
                              </span>
                            </div>
                            <div>
                              <span className="font-semibold text-slate-500">Metric Proof: </span>
                              <span className="font-mono text-slate-900">
                                {item.citations.metric_proof}
                              </span>
                            </div>
                            <div>
                              <span className="font-semibold text-slate-500">Policy Rule: </span>
                              <span className="text-slate-800">
                                {item.citations.policy_citation}
                              </span>
                            </div>
                            <div>
                              <span className="font-semibold text-slate-500">Audit Log: </span>
                              <span className="font-mono text-slate-600">
                                {item.citations.audit_log_citation}
                              </span>
                            </div>
                          </div>
                        </div>

                        <div className="flex flex-col items-center justify-center rounded-lg border border-slate-200/80 bg-slate-100/70 p-2 md:col-span-5">
                          {item.citations.visual_crop_data_url ? (
                            <>
                              <img
                                src={item.citations.visual_crop_data_url}
                                alt={`Evidence crop for ${item.case_number}`}
                                className="max-h-40 w-auto rounded border border-slate-200 bg-white shadow-2xs"
                              />
                              <span className="mt-1.5 text-[10px] font-medium text-slate-500">
                                Cropped Bounding-Box Proof
                              </span>
                            </>
                          ) : (
                            <span className="text-[11px] text-slate-400">
                              Visual crop preview unavailable
                            </span>
                          )}
                        </div>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
