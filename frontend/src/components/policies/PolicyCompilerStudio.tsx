"use client";

import Link from "next/link";
import { useState } from "react";
import { CheckCircle2, Play, RefreshCw, ShieldAlert, Sparkles } from "lucide-react";
import { api } from "@/lib/api";
import { useLiveStream } from "@/lib/sse";
import type { PolicyItem } from "@/lib/types";

const PRESET_RULES = [
  "Auto-approve freight surcharges under $50 for Tier-1 vendors",
  "Quarantine any invoice with a grand total over $4,000 for Tier-1 vendors",
  "Quarantine freight surcharges over $25 for Tier-1 vendors",
  "Require CFO approval for any variance over $500",
];

interface ReEvalBannerState {
  evaluatedCount: number;
  promoted: Array<{ case_id: number; case_number: string; from_state: string; to_state: string }>;
  demoted: Array<{ case_id: number; case_number: string; from_state: string; to_state: string }>;
  unchangedCount: number;
  skippedFraudCount: number;
}

export function PolicyCompilerStudio({
  policies,
  onChanged,
  onPolicyUpdated,
}: {
  policies: PolicyItem[];
  onChanged: () => void;
  onPolicyUpdated?: (updated: PolicyItem) => void;
}) {
  const { refreshRoi } = useLiveStream();
  const [ruleText, setRuleText] = useState(PRESET_RULES[0]);
  const [ruleName, setRuleName] = useState("");
  const [includeApproved, setIncludeApproved] = useState(true);
  const [preview, setPreview] = useState<{
    name: string;
    natural_language_rule: string;
    compiled_rule_json: PolicyItem["compiled_rule_json"];
  } | null>(null);
  const [reevalBanner, setReevalBanner] = useState<ReEvalBannerState | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [togglingId, setTogglingId] = useState<number | null>(null);

  const compilePreview = async () => {
    setBusy("compile");
    try {
      const res = await api.compilePolicy(ruleText, ruleName || undefined);
      setPreview(res);
    } finally {
      setBusy(null);
    }
  };

  const savePolicy = async () => {
    if (!preview) return;
    setBusy("save");
    try {
      await api.createPolicy(preview);
      setPreview(null);
      setRuleName("");
      onChanged();
    } finally {
      setBusy(null);
    }
  };

  const reEvaluate = async () => {
    setBusy("reeval");
    try {
      const res = await api.reEvaluatePolicies(includeApproved);
      setReevalBanner({
        evaluatedCount: res.evaluated_count,
        promoted: res.promoted_to_approved || [],
        demoted: res.demoted_to_quarantined || [],
        unchangedCount: res.unchanged_count ?? 0,
        skippedFraudCount: res.skipped_fraud_cases.length,
      });
      await refreshRoi();
      onChanged();
    } finally {
      setBusy(null);
    }
  };

  const togglePolicyRow = async (policy: PolicyItem) => {
    setTogglingId(policy.id);
    try {
      const updated = await api.togglePolicy(policy.id);
      if (onPolicyUpdated) {
        onPolicyUpdated(updated);
      } else {
        onChanged();
      }
    } finally {
      setTogglingId(null);
    }
  };

  return (
    <div className="space-y-6">
      <div className="rounded-xl border border-slate-200/80 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-100 pb-4">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold tracking-tight text-slate-900">
              <span className="flex h-6 w-6 items-center justify-center rounded-md bg-blue-50 text-blue-600 ring-1 ring-blue-200/60">
                <Sparkles className="h-3.5 w-3.5" />
              </span>
              Natural-Language Policy Compiler (Bidirectional)
            </h2>
            <p className="mt-1 text-xs text-slate-500">
              Compile permissive or stricter AP rules into JSON AST. Stricter rules (priority 200) can demote AUTO_APPROVED cases back to QUARANTINED and void GL entries.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-slate-200/80 bg-slate-50/70 px-3 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-100/80">
              <input
                type="checkbox"
                checked={includeApproved}
                onChange={(e) => setIncludeApproved(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-slate-300 text-blue-600 focus:ring-blue-500"
              />
              Include Auto-Approved Cases
            </label>
            <button
              onClick={() => void reEvaluate()}
              disabled={busy !== null}
              className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white shadow-xs transition-all duration-200 ease-out hover:bg-emerald-700 active:scale-[0.99] disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${busy === "reeval" ? "animate-spin" : ""}`} />
              {busy === "reeval" ? "Re-Evaluating..." : "Re-Evaluate All Active Cases"}
            </button>
          </div>
        </div>

        {reevalBanner && (
          <div
            className={`mt-4 rounded-xl border px-4 py-3 text-xs ${
              reevalBanner.demoted.length > 0
                ? "border-amber-200/80 bg-amber-50/70 text-amber-900"
                : "border-emerald-200/80 bg-emerald-50/70 text-emerald-800"
            }`}
          >
            <div className="flex flex-wrap items-center gap-2 font-semibold tabular-nums">
              {reevalBanner.demoted.length > 0 ? (
                <ShieldAlert className="h-4 w-4 shrink-0 text-amber-600" />
              ) : (
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
              )}
              <span>
                Evaluated {reevalBanner.evaluatedCount} case(s):{" "}
                {reevalBanner.demoted.length} flipped to Quarantined ·{" "}
                {reevalBanner.promoted.length} flipped to Auto-Approved ·{" "}
                {reevalBanner.unchangedCount} unchanged
                {reevalBanner.skippedFraudCount > 0 &&
                  ` · ${reevalBanner.skippedFraudCount} protected fraud hold(s) skipped`}
              </span>
            </div>
            {(reevalBanner.demoted.length > 0 || reevalBanner.promoted.length > 0) && (
              <div className="mt-2 flex flex-wrap gap-2">
                {reevalBanner.demoted.map((c) => (
                  <Link
                    key={`dem-${c.case_id}`}
                    href={`/cases/${c.case_id}`}
                    className="rounded-md border border-rose-200 bg-rose-100/80 px-2 py-0.5 font-mono text-[11px] font-semibold text-rose-800 hover:underline"
                  >
                    {c.case_number}: {c.from_state} → {c.to_state}
                  </Link>
                ))}
                {reevalBanner.promoted.map((c) => (
                  <Link
                    key={`pro-${c.case_id}`}
                    href={`/cases/${c.case_id}`}
                    className="rounded-md border border-emerald-200 bg-emerald-100/80 px-2 py-0.5 font-mono text-[11px] font-semibold text-emerald-800 hover:underline"
                  >
                    {c.case_number}: {c.from_state} → {c.to_state}
                  </Link>
                ))}
              </div>
            )}
          </div>
        )}

        <div className="mt-4 flex flex-wrap gap-2">
          {PRESET_RULES.map((preset) => (
            <button
              key={preset}
              onClick={() => setRuleText(preset)}
              className={`rounded-full border px-3 py-1 text-[11px] font-medium transition-all duration-200 ease-out active:scale-[0.99] ${
                ruleText === preset
                  ? "border-blue-300 bg-blue-50 text-blue-700 shadow-2xs"
                  : "border-slate-200/80 bg-slate-50/70 text-slate-600 hover:border-blue-200 hover:bg-blue-50/50 hover:text-slate-900"
              }`}
            >
              {preset}
            </button>
          ))}
        </div>

        <div className="mt-3.5 grid grid-cols-1 gap-3 md:grid-cols-3">
          <input
            type="text"
            value={ruleName}
            onChange={(e) => setRuleName(e.target.value)}
            placeholder="Optional policy name..."
            className="rounded-lg border border-slate-200 bg-slate-50/50 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 transition-colors focus:border-blue-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/15"
          />
          <input
            type="text"
            value={ruleText}
            onChange={(e) => setRuleText(e.target.value)}
            placeholder="Type an AP policy in plain English..."
            className="rounded-lg border border-slate-200 bg-slate-50/50 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 transition-colors focus:border-blue-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/15 md:col-span-2"
          />
        </div>

        <div className="mt-3.5 flex flex-wrap items-center gap-2.5">
          <button
            onClick={() => void compilePreview()}
            disabled={busy !== null}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white shadow-xs transition-all duration-200 ease-out hover:bg-slate-800 active:scale-[0.99] disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" />
            Compile to JSON AST
          </button>
          {preview && (
            <button
              onClick={() => void savePolicy()}
              disabled={busy !== null}
              className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-b from-blue-500 to-blue-600 px-3.5 py-2 text-xs font-semibold text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.2),0_1px_2px_rgba(37,99,235,0.25)] transition-all duration-200 ease-out hover:from-blue-600 hover:to-blue-700 active:scale-[0.99] disabled:opacity-50"
            >
              Save &amp; Activate Policy
            </button>
          )}
        </div>

        {preview && (
          <pre className="mt-4 overflow-x-auto rounded-xl border border-slate-800 bg-slate-900 p-4 font-mono text-[11px] leading-relaxed text-emerald-300 shadow-inner">
            {JSON.stringify(preview.compiled_rule_json, null, 2)}
          </pre>
        )}
      </div>

      <div className="overflow-hidden rounded-xl border border-slate-200/80 bg-white shadow-xs">
        <div className="flex items-center justify-between border-b border-slate-100 bg-slate-50/60 px-5 py-3.5">
          <h3 className="text-sm font-semibold tracking-tight text-slate-900">
            Active &amp; Historical Policies ({policies.length})
          </h3>
        </div>
        <div className="divide-y divide-slate-100">
          {policies.map((p) => (
            <div
              key={p.id}
              className={`flex flex-wrap items-center justify-between gap-4 p-4 transition-all duration-200 ${
                p.is_active ? "bg-white hover:bg-slate-50/50" : "bg-slate-50/70 opacity-75"
              }`}
            >
              <div className="min-w-0 flex-1 space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-xs font-semibold text-slate-900">
                    {p.name}
                  </span>
                  <span className="rounded-md border border-slate-200/80 bg-slate-100/80 px-2 py-0.5 font-mono text-[10px] font-medium text-slate-700 tabular-nums">
                    {p.compiled_rule_json.scope} → {p.compiled_rule_json.action} (pri{" "}
                    {p.compiled_rule_json.priority})
                  </span>
                </div>
                <p className="text-xs text-slate-600">{p.natural_language_rule}</p>
                <pre className="mt-1 overflow-x-auto rounded-lg border border-slate-200/70 bg-slate-900/95 px-3 py-1.5 font-mono text-[10px] text-slate-200">
                  {JSON.stringify(p.compiled_rule_json.conditions)}
                </pre>
              </div>

              <div className="flex shrink-0 items-center gap-2.5">
                <span
                  className={`text-xs font-semibold ${
                    p.is_active ? "text-emerald-700" : "text-slate-400"
                  }`}
                >
                  {p.is_active ? "Active" : "Inactive"}
                </span>
                <button
                  type="button"
                  role="switch"
                  aria-checked={p.is_active}
                  aria-label={`Toggle policy ${p.name}`}
                  disabled={togglingId === p.id}
                  onClick={() => void togglePolicyRow(p)}
                  className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-emerald-500/40 focus:ring-offset-1 disabled:opacity-50 ${
                    p.is_active ? "bg-emerald-500" : "bg-slate-300"
                  }`}
                >
                  <span
                    className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-sm ring-0 transition duration-200 ease-in-out ${
                      p.is_active ? "translate-x-5" : "translate-x-0"
                    }`}
                  />
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
