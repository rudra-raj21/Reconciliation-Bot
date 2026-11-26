"use client";

import { Terminal } from "lucide-react";
import { useLiveStream } from "@/lib/sse";

export function LiveTraceDrawer() {
  const { events } = useLiveStream();
  const recent = [...events].reverse().slice(0, 35);

  return (
    <div className="flex h-full flex-col overflow-hidden rounded-xl border border-slate-800/90 bg-slate-950 text-slate-100 shadow-[0_4px_12px_rgba(15,23,42,0.08)]">
      <div className="flex items-center justify-between border-b border-slate-800/90 bg-slate-900/60 px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="flex h-5 w-5 items-center justify-center rounded bg-emerald-500/15 text-emerald-400">
            <Terminal className="h-3.5 w-3.5" />
          </span>
          <h3 className="font-display text-xs font-semibold tracking-tight text-white">
            Live Agent Reasoning Trace &amp; Audit Log
          </h3>
        </div>
        <span className="rounded-full border border-slate-800 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-slate-400 tabular-nums">
          {events.length} events
        </span>
      </div>

      <div className="max-h-[480px] flex-1 overflow-y-auto p-3.5 font-mono text-[11px]">
        {recent.length === 0 ? (
          <p className="py-8 text-center text-slate-500">
            Waiting for agent execution events...
          </p>
        ) : (
          <div className="relative space-y-2.5 pl-4 before:absolute before:inset-y-1 before:left-1.5 before:w-px before:bg-slate-800">
            {recent.map((ev, i) => {
              const ts = ev.created_at || ev.timestamp || "";
              const timeShort = ts ? ts.slice(11, 19) : "";
              return (
                <div
                  key={`${ev.id ?? i}-${ev.step_name}`}
                  className="animate-sse-in relative rounded-lg border border-slate-800/90 bg-slate-900/80 p-2.5 transition-colors hover:border-slate-700"
                >
                  <span className="absolute top-3 -left-[13px] h-2 w-2 rounded-full border border-slate-950 bg-sky-400" />
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-sky-300">
                      {ev.step_name}
                    </span>
                    <span className="text-[10px] text-slate-500 tabular-nums">
                      {timeShort} • {ev.duration_ms}ms
                    </span>
                  </div>
                  <p className="mt-1 font-sans text-[11px] leading-relaxed text-slate-300">
                    {ev.message}
                  </p>
                  <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[10px] text-slate-500 tabular-nums">
                    <span className="rounded bg-slate-800/80 px-1.5 py-0.5 text-slate-400">
                      actor:{ev.actor}
                    </span>
                    {ev.to_state && (
                      <span className="rounded bg-emerald-500/10 px-1.5 py-0.5 text-emerald-400">
                        {ev.from_state ? `${ev.from_state} → ` : ""}
                        {ev.to_state}
                      </span>
                    )}
                    {ev.document_sha256 && (
                      <span className="text-slate-500">
                        sha256:{ev.document_sha256.slice(0, 10)}
                      </span>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
