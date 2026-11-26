"use client";

import { useState } from "react";
import {
  Activity,
  ChevronDown,
  DollarSign,
  Download,
  FileSpreadsheet,
  FileText,
  Presentation,
  ShieldAlert,
  Zap,
} from "lucide-react";
import { BoardroomBriefDrawer } from "@/components/reports/BoardroomBriefDrawer";
import { API_BASE } from "@/lib/api";
import { useLiveStream } from "@/lib/sse";

function fmtCurrency(val: string | undefined) {
  const num = Number(val || "0");
  return num.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 2,
  });
}

export function RoiBanner() {
  const { roi, connected } = useLiveStream();
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);

  return (
    <>
      <header className="border-b border-slate-800/90 bg-slate-950 text-white">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-4 px-6 py-4">
          <div className="flex items-center gap-3.5">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-blue-600/30 to-emerald-500/20 ring-1 ring-white/10 shadow-[inset_0_1px_0_rgba(255,255,255,0.15)]">
              <Zap className="h-5 w-5 text-emerald-400" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="font-display text-sm font-semibold tracking-tight text-white">
                  Autonomous 3-Way AP Reconciliation Bot
                </h1>

                <span
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors duration-200 ${
                    connected
                      ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                      : "border-amber-500/30 bg-amber-500/10 text-amber-300"
                  }`}
                >
                  <span className="relative flex h-2 w-2 items-center justify-center">
                    {connected && (
                      <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
                    )}
                    <span
                      className={`relative inline-flex h-1.5 w-1.5 rounded-full ${
                        connected ? "bg-emerald-400" : "bg-amber-400"
                      }`}
                    />
                  </span>
                  {connected ? "SSE Live" : "Connecting..."}
                </span>

                <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-700/80 bg-slate-900/90 px-2.5 py-0.5 text-[11px] font-medium text-slate-100 shadow-xs">
                  <span className="relative flex h-2 w-2 items-center justify-center">
                    <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
                    <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-emerald-500" />
                  </span>
                  Live Gemini 3.8 Flash
                </span>
              </div>
              <p className="mt-0.5 text-xs text-slate-400">
                Hybrid Multimodal IDP + Deterministic Python Decimal Math Engine
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 sm:gap-3">
              {/* Metric 1: Touchless Rate */}
              <div className="relative overflow-hidden rounded-xl border border-slate-800/90 bg-slate-900/75 px-4 py-2.5 transition-all duration-200 hover:border-slate-700">
                <div className="absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-sky-400 to-blue-500" />
                <div className="flex items-center gap-3">
                  <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/10 text-sky-400 ring-1 ring-sky-400/20">
                    <Activity className="h-4 w-4" />
                  </div>
                  <div>
                    <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                      Touchless Rate
                    </div>
                    <div className="mt-0.5 flex items-baseline gap-1.5 font-mono text-xl font-bold tracking-tight text-white tabular-nums">
                      <span>
                        {roi ? `${roi.touchless_rate_pct.toFixed(1)}%` : "0.0%"}
                      </span>
                      <span className="text-xs font-medium text-slate-400 tabular-nums">
                        ({roi?.auto_approved_count ?? 0}/{roi?.total_cases ?? 0})
                      </span>
                    </div>
                  </div>
                </div>
              </div>

              {/* Metric 2: Overbill & Fraud Stopped */}
              <div className="relative overflow-hidden rounded-xl border border-slate-800/90 bg-slate-900/75 px-4 py-2.5 transition-all duration-200 hover:border-slate-700">
                <div className="absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-rose-400 to-amber-400" />
                <div className="flex items-center gap-3">
                  <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-rose-500/10 text-rose-400 ring-1 ring-rose-400/20">
                    <ShieldAlert className="h-4 w-4" />
                  </div>
                  <div>
                    <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                      Overbill &amp; Fraud Stopped
                    </div>
                    <div className="mt-0.5 font-mono text-xl font-bold tracking-tight text-rose-300 tabular-nums">
                      {fmtCurrency(roi?.overbilling_and_fraud_prevented)}
                    </div>
                  </div>
                </div>
              </div>

              {/* Metric 3: Discounts Captured */}
              <div className="relative overflow-hidden rounded-xl border border-slate-800/90 bg-slate-900/75 px-4 py-2.5 transition-all duration-200 hover:border-slate-700">
                <div className="absolute inset-x-0 top-0 h-[2px] bg-gradient-to-r from-emerald-400 to-teal-400" />
                <div className="flex items-center gap-3">
                  <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-500/10 text-emerald-400 ring-1 ring-emerald-400/20">
                    <DollarSign className="h-4 w-4" />
                  </div>
                  <div>
                    <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                      Discounts Captured
                    </div>
                    <div className="mt-0.5 font-mono text-xl font-bold tracking-tight text-emerald-300 tabular-nums">
                      {fmtCurrency(roi?.discounts_captured)}
                    </div>
                  </div>
                </div>
              </div>
            </div>

            {/* One-Click Export Boardroom Brief Split Button */}
            <div className="relative">
              <div className="inline-flex overflow-hidden rounded-xl border border-blue-400/30 bg-gradient-to-b from-blue-500 to-blue-600 shadow-[inset_0_1px_0_rgba(255,255,255,0.2),0_1px_2px_rgba(37,99,235,0.3)]">
                <button
                  type="button"
                  onClick={() => {
                    setMenuOpen(false);
                    setDrawerOpen(true);
                  }}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2.5 text-xs font-semibold text-white transition-colors hover:bg-white/10 active:scale-[0.99]"
                >
                  <Presentation className="h-3.5 w-3.5" />
                  Export Boardroom Brief
                </button>
                <button
                  type="button"
                  onClick={() => setMenuOpen((o) => !o)}
                  aria-label="Toggle Boardroom Brief export formats"
                  className="flex items-center border-l border-white/20 px-2 text-white transition-colors hover:bg-white/10"
                >
                  <ChevronDown className="h-3.5 w-3.5" />
                </button>
              </div>

              {menuOpen && (
                <div className="absolute right-0 z-40 mt-2 w-56 overflow-hidden rounded-xl border border-slate-200 bg-white py-1.5 text-slate-800 shadow-xl">
                  <button
                    onClick={() => {
                      setMenuOpen(false);
                      setDrawerOpen(true);
                    }}
                    className="flex w-full items-center gap-2 px-3.5 py-2 text-left text-xs font-semibold text-slate-900 hover:bg-slate-50"
                  >
                    <Presentation className="h-3.5 w-3.5 text-blue-600" />
                    Open Preview Drawer
                  </button>
                  <div className="my-1 border-t border-slate-100" />
                  <a
                    href={`${API_BASE}/api/v1/reports/boardroom-brief?format=pdf`}
                    onClick={() => setMenuOpen(false)}
                    className="flex items-center gap-2 px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                  >
                    <Download className="h-3.5 w-3.5 text-rose-600" />
                    Executive PDF (.pdf)
                  </a>
                  <a
                    href={`${API_BASE}/api/v1/reports/boardroom-brief?format=md`}
                    onClick={() => setMenuOpen(false)}
                    className="flex items-center gap-2 px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                  >
                    <FileText className="h-3.5 w-3.5 text-blue-600" />
                    Boardroom Markdown (.md)
                  </a>
                  <a
                    href={`${API_BASE}/api/v1/reports/boardroom-brief?format=csv`}
                    onClick={() => setMenuOpen(false)}
                    className="flex items-center gap-2 px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                  >
                    <FileSpreadsheet className="h-3.5 w-3.5 text-emerald-600" />
                    Audit Citations CSV (.csv)
                  </a>
                </div>
              )}
            </div>
          </div>
        </div>
      </header>

      <BoardroomBriefDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
      />
    </>
  );
}
