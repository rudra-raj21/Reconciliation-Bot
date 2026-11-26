"use client";

import { useState } from "react";
import { Play, RotateCcw, Sparkles } from "lucide-react";
import { api } from "@/lib/api";

const SCENARIOS = [
  {
    id: "1",
    title: "Clean Touchless Match",
    subtitle: "2/10 Net 30 -> Auto-Approved + GL + Discount",
  },
  {
    id: "2",
    title: "Messy Reality Match",
    subtitle: "Skewed GRN + Semantic + 5 boxes x 12 UOM",
  },
  {
    id: "3",
    title: "Partial & Damaged Overbill",
    subtitle: "70 OK / 10 Damaged / 20 Backorder -> Credit Loop",
  },
  {
    id: "4",
    title: "Fraud & Duplicate Trap",
    subtitle: "INV-8841A + BEC Swapped Bank Account Block",
  },
  {
    id: "5",
    title: "Live NL Policy Hold",
    subtitle: "$42 Tier-1 Freight -> Flip via Policy Studio",
  },
];

export function DemoSuitePanel({ onComplete }: { onComplete: () => void }) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const runBatch = async () => {
    setBusy("batch");
    setError(null);
    try {
      await api.runDemoBatch();
      onComplete();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run batch");
    } finally {
      setBusy(null);
    }
  };

  const runOne = async (id: string) => {
    setBusy(id);
    setError(null);
    try {
      await api.runDemoScenario(id);
      onComplete();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run scenario");
    } finally {
      setBusy(null);
    }
  };

  const resetAll = async () => {
    setBusy("reset");
    setError(null);
    try {
      await api.resetDemo();
      onComplete();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to reset");
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="rounded-xl border border-slate-200/80 bg-white p-5 shadow-[0_1px_3px_rgba(15,23,42,0.03),0_1px_2px_rgba(15,23,42,0.02)]">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="font-display flex items-center gap-2 text-base font-semibold tracking-tight text-slate-900">
            <span className="flex h-6 w-6 items-center justify-center rounded-md bg-blue-50 text-blue-600 ring-1 ring-blue-100">
              <Sparkles className="h-3.5 w-3.5" />
            </span>
            5-Scenario Live Demo Suite
          </h2>
          <p className="mt-0.5 text-xs text-slate-500">
            Generates real ReportLab PDFs &amp; perspective-warped mobile GRN images and runs the full hybrid pipeline.
          </p>
        </div>
        <div className="flex items-center gap-2.5">
          <button
            onClick={resetAll}
            disabled={busy !== null}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 shadow-2xs transition-all duration-200 ease-out hover:border-slate-300 hover:bg-slate-50 active:scale-[0.99] disabled:opacity-50"
          >
            <RotateCcw className="h-3.5 w-3.5 text-slate-500" />
            Reset Demo
          </button>
          <button
            onClick={runBatch}
            disabled={busy !== null}
            className="inline-flex items-center gap-2 rounded-lg bg-gradient-to-b from-blue-600 to-blue-700 px-4 py-2 text-xs font-semibold text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.2),0_1px_2px_rgba(29,78,216,0.3)] transition-all duration-200 ease-out hover:from-blue-500 hover:to-blue-700 active:scale-[0.99] disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5 fill-current" />
            {busy === "batch"
              ? "Running 5 Scenarios..."
              : "Load & Run 5-Scenario Demo Batch"}
          </button>
        </div>
      </div>

      {error && (
        <div className="mt-3 rounded-lg border border-rose-200/80 bg-rose-50/90 px-3.5 py-2 text-xs font-medium text-rose-700">
          {error}
        </div>
      )}

      <div className="mt-4 grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
        {SCENARIOS.map((sc) => (
          <button
            key={sc.id}
            onClick={() => runOne(sc.id)}
            disabled={busy !== null}
            className="group flex flex-col items-start rounded-xl border border-slate-200/80 bg-slate-50/60 p-3 text-left transition-all duration-200 ease-out hover:-translate-y-0.5 hover:border-blue-300/90 hover:bg-blue-50/40 hover:shadow-xs active:scale-[0.99] disabled:opacity-50"
          >
            <div className="flex w-full items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <span className="inline-flex h-4 w-4 items-center justify-center rounded bg-slate-200/80 font-mono text-[10px] font-bold text-slate-700 transition-colors group-hover:bg-blue-600 group-hover:text-white">
                  {sc.id}
                </span>
                <span className="font-display text-xs font-semibold tracking-tight text-slate-900">
                  {sc.title}
                </span>
              </div>
              <span className="text-[10px] font-semibold text-blue-600 opacity-80 transition-opacity group-hover:opacity-100">
                {busy === sc.id ? "Running..." : "Run →"}
              </span>
            </div>
            <span className="mt-1.5 text-[11px] leading-snug text-slate-500">
              {sc.subtitle}
            </span>
          </button>
        ))}
      </div>
    </section>
  );
}
