"use client";

import { useCallback, useEffect, useState } from "react";
import { CasesTable } from "@/components/cases/CasesTable";
import { LiveTraceDrawer } from "@/components/cases/LiveTraceDrawer";
import { DemoSuitePanel } from "@/components/demo/DemoSuitePanel";
import { IngestDropzone } from "@/components/upload/IngestDropzone";
import { api } from "@/lib/api";
import { useLiveStream } from "@/lib/sse";
import type { CaseSummary } from "@/lib/types";

export default function OperationsWorkbenchPage() {
  const [cases, setCases] = useState<CaseSummary[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const { lastUpdateTick } = useLiveStream();

  const loadCases = useCallback(async () => {
    try {
      const res = await api.listCases(statusFilter || undefined);
      setCases(res.cases);
    } catch {
      // ignore during startup
    }
  }, [statusFilter]);

  useEffect(() => {
    void loadCases();
  }, [loadCases, lastUpdateTick]);

  return (
    <div className="space-y-6">
      <DemoSuitePanel onComplete={() => void loadCases()} />

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
        <div className="space-y-4 xl:col-span-8">
          <div className="inline-flex flex-wrap items-center gap-1 rounded-xl border border-slate-200/80 bg-white/80 p-1 shadow-2xs">
            {["", "AUTO_APPROVED", "DISPUTED", "QUARANTINED", "INVESTIGATING", "REJECTED"].map(
              (st) => (
                <button
                  key={st || "ALL"}
                  onClick={() => setStatusFilter(st)}
                  className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-all duration-200 ease-out ${
                    statusFilter === st
                      ? "bg-slate-900 text-white shadow-xs"
                      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                  }`}
                >
                  {st || "All Cases"}
                </button>
              )
            )}
          </div>
          <CasesTable cases={cases} />
        </div>

        <div className="space-y-4 xl:col-span-4">
          <IngestDropzone onUploaded={() => void loadCases()} />
          <LiveTraceDrawer />
        </div>
      </div>
    </div>
  );
}
