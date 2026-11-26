"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { ArrowLeft, Download, Link2 } from "lucide-react";
import { statusBadge } from "@/components/cases/CasesTable";
import { DiscrepancyPanel } from "@/components/inspector/DiscrepancyPanel";
import { SplitEvidenceViewer } from "@/components/inspector/SplitEvidenceViewer";
import { API_BASE, api } from "@/lib/api";
import { useLiveStream } from "@/lib/sse";
import type {
  CaseDetail,
  DiscrepancyItem,
  DocumentListItem,
  LineAlignmentItem,
} from "@/lib/types";

function CaseInspectorContent() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const caseId = params.id;
  const discParam = searchParams.get("discrepancy");
  const [detail, setDetail] = useState<CaseDetail | null>(null);
  const [selectedDisc, setSelectedDisc] = useState<DiscrepancyItem | null>(null);
  const [selectedAlign, setSelectedAlign] = useState<LineAlignmentItem | null>(null);
  const [availablePos, setAvailablePos] = useState<DocumentListItem[]>([]);
  const [availableGrns, setAvailableGrns] = useState<DocumentListItem[]>([]);
  const [selectedPoId, setSelectedPoId] = useState<string>("");
  const [selectedGrnId, setSelectedGrnId] = useState<string>("");
  const [linkingBusy, setLinkingBusy] = useState(false);
  const [linkMsg, setLinkMsg] = useState<string | null>(null);
  const { lastUpdateTick } = useLiveStream();

  const load = useCallback(async () => {
    if (!caseId) return;
    try {
      const res = await api.getCaseDetail(caseId);
      setDetail(res);

      const requestedIdx =
        discParam !== null && !Number.isNaN(Number(discParam))
          ? Math.max(0, Math.min(res.discrepancies.length - 1, Number(discParam)))
          : null;

      setSelectedDisc((prev) => {
        if (requestedIdx !== null && res.discrepancies[requestedIdx]) {
          return res.discrepancies[requestedIdx];
        }
        return prev
          ? res.discrepancies.find((d) => d.code === prev.code) ??
              res.discrepancies[0] ??
              null
          : res.discrepancies[0] ?? null;
      });

      if (res.documents.PO.length === 0 || res.documents.GRN.length === 0) {
        const [posRes, grnsRes] = await Promise.all([
          api.listDocuments("PO"),
          api.listDocuments("GRN"),
        ]);
        setAvailablePos(posRes.documents);
        setAvailableGrns(grnsRes.documents);
      }
    } catch {
      // ignore
    }
  }, [caseId, discParam]);

  useEffect(() => {
    void load();
  }, [load, lastUpdateTick]);

  useEffect(() => {
    if (discParam !== null && detail) {
      const el = document.getElementById("evidence-viewer-anchor");
      if (el) {
        el.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    }
  }, [discParam, detail?.id]);

  const handleManualLink = async (role: "PO" | "GRN", docIdStr: string) => {
    if (!detail || !docIdStr) return;
    setLinkingBusy(true);
    setLinkMsg(null);
    try {
      const updated = await api.manualLinkDocument(
        detail.id,
        Number(docIdStr),
        role
      );
      setDetail(updated);
      setLinkMsg(`Attached ${role} and re-ran 3-way reconciliation (${updated.status}).`);
    } finally {
      setLinkingBusy(false);
    }
  };

  if (!detail) {
    return (
      <div className="rounded-xl border border-slate-200/80 bg-white p-12 text-center text-sm text-slate-500 shadow-xs">
        Loading Split-Screen Visual Evidence Inspector...
      </div>
    );
  }

  const badge = statusBadge(detail.status);
  const missingPo = detail.documents.PO.length === 0;
  const missingGrn = detail.documents.GRN.length === 0;

  return (
    <div className="space-y-6">
      {/* Header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-200/80 bg-white p-4 shadow-xs">
        <div className="flex items-center gap-3.5">
          <Link
            href="/"
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200/80 bg-slate-50/70 px-3 py-1.5 text-xs font-medium text-slate-700 transition-all duration-200 ease-out hover:border-slate-300 hover:bg-white hover:text-slate-900 active:scale-[0.99]"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Queue
          </Link>
          <div>
            <div className="flex flex-wrap items-center gap-2.5">
              <h1 className="font-mono text-base font-bold tracking-tight text-slate-900">
                {detail.case_number}
              </h1>
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${badge.cls}`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${badge.dotCls}`} />
                {detail.status}
              </span>
            </div>
            <p className="mt-0.5 text-xs text-slate-500">
              <span className="font-medium text-slate-700">{detail.vendor_name}</span>
              {" • "}
              PO:{" "}
              <span className="font-mono text-slate-700">
                {detail.po_number || "Unlinked"}
              </span>
              {" • "}
              <span>{detail.linking_method}</span>
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="rounded-lg border border-slate-200/80 bg-slate-50/80 px-3.5 py-2 text-xs tabular-nums">
            <span className="text-slate-500">Billed: </span>
            <span className="font-mono font-semibold text-slate-800">
              ${Number(detail.original_billed_total).toLocaleString()}
            </span>
            {Number(detail.credit_adjusted_total) > 0 && (
              <span className="mx-1.5 font-mono font-medium text-emerald-700">
                (-${Number(detail.credit_adjusted_total).toLocaleString()} CN)
              </span>
            )}
            <span className="mx-1.5 text-slate-300">→</span>
            <span className="text-slate-500">Net Payable: </span>
            <span className="font-mono font-bold text-slate-900">
              ${Number(detail.net_payable_amount).toLocaleString()}
            </span>
          </div>

          <a
            href={`${API_BASE}/api/v1/cases/${detail.id}/audit-pack?format=json`}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700 transition-all duration-200 ease-out hover:border-slate-300 hover:bg-slate-50 active:scale-[0.99]"
          >
            <Download className="h-3.5 w-3.5 text-slate-500" />
            Audit JSON
          </a>
          <a
            href={`${API_BASE}/api/v1/cases/${detail.id}/audit-pack?format=pdf`}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white shadow-xs transition-all duration-200 ease-out hover:bg-slate-800 active:scale-[0.99]"
          >
            <Download className="h-3.5 w-3.5" />
            Audit PDF
          </a>
        </div>
      </div>

      {/* Document Linking Diagnostics & Manual Re-Link */}
      {(missingPo || missingGrn) && (
        <div className="rounded-xl border border-sky-200/80 bg-sky-50/60 p-4 shadow-xs">
          <div className="flex items-start justify-between gap-4">
            <div>
              <h3 className="flex items-center gap-2 text-sm font-semibold tracking-tight text-sky-950">
                <Link2 className="h-4 w-4 text-sky-600" />
                Document Linking Diagnostics &amp; Manual Re-Link
              </h3>
              <p className="mt-1 text-xs text-sky-900/80">
                Invoice <strong className="font-mono">{detail.invoice_number}</strong> searched for PO Reference:{" "}
                <code className="rounded border border-sky-200 bg-white px-1.5 py-0.5 font-mono text-[11px] font-semibold text-sky-900">
                  {detail.po_number_ref_searched || "None extracted"}
                </code>
                . Attach an uploaded document below to re-reconcile immediately:
              </p>
            </div>
          </div>

          <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
            {missingPo && (
              <div className="flex items-center gap-2 rounded-lg border border-sky-200/80 bg-white p-2.5 shadow-xs">
                <select
                  value={selectedPoId}
                  onChange={(e) => setSelectedPoId(e.target.value)}
                  className="min-w-0 flex-1 rounded-md border border-slate-200 bg-slate-50/50 px-2.5 py-1.5 text-xs text-slate-800 focus:border-blue-500 focus:outline-none"
                >
                  <option value="">Select existing PO...</option>
                  {availablePos.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.doc_number} — {p.vendor_name_raw} (${Number(p.grand_total).toLocaleString()})
                    </option>
                  ))}
                </select>
                <button
                  disabled={!selectedPoId || linkingBusy}
                  onClick={() => void handleManualLink("PO", selectedPoId)}
                  className="shrink-0 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white transition-all duration-200 ease-out hover:bg-blue-700 active:scale-[0.99] disabled:opacity-50"
                >
                  Link Existing PO
                </button>
              </div>
            )}

            {missingGrn && (
              <div className="flex items-center gap-2 rounded-lg border border-sky-200/80 bg-white p-2.5 shadow-xs">
                <select
                  value={selectedGrnId}
                  onChange={(e) => setSelectedGrnId(e.target.value)}
                  className="min-w-0 flex-1 rounded-md border border-slate-200 bg-slate-50/50 px-2.5 py-1.5 text-xs text-slate-800 focus:border-emerald-500 focus:outline-none"
                >
                  <option value="">Select existing GRN...</option>
                  {availableGrns.map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.doc_number} (PO Ref: {g.po_number_ref || "N/A"}) — {g.vendor_name_raw}
                    </option>
                  ))}
                </select>
                <button
                  disabled={!selectedGrnId || linkingBusy}
                  onClick={() => void handleManualLink("GRN", selectedGrnId)}
                  className="shrink-0 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white transition-all duration-200 ease-out hover:bg-emerald-700 active:scale-[0.99] disabled:opacity-50"
                >
                  Link Existing GRN
                </button>
              </div>
            )}
          </div>

          {linkMsg && (
            <p className="mt-2.5 text-xs font-medium text-emerald-700">{linkMsg}</p>
          )}
        </div>
      )}

      {/* Synchronized 3-Pane Split-Screen Evidence Viewer */}
      <div id="evidence-viewer-anchor">
        <SplitEvidenceViewer
          detail={detail}
          selectedDiscrepancy={selectedDisc}
          selectedAlignment={selectedAlign}
        />
      </div>

      {/* Discrepancy & Action Panel */}
      <DiscrepancyPanel
        detail={detail}
        selectedDiscrepancy={selectedDisc}
        onSelectDiscrepancy={(d) => {
          setSelectedAlign(null);
          setSelectedDisc(d);
        }}
        onMutated={() => void load()}
      />

      {/* Semantic Alignment + Immutable Audit Trail */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-xl border border-slate-200/80 bg-white p-5 shadow-xs">
          <h3 className="text-sm font-semibold tracking-tight text-slate-900">
            Semantic Line Alignment &amp; UOM Normalization
          </h3>
          <p className="mt-0.5 text-xs text-slate-500">
            Click a row to highlight matching PO, GRN &amp; Invoice lines above
          </p>
          <div className="mt-3.5 space-y-2.5">
            {detail.line_alignments.length === 0 ? (
              <p className="rounded-lg border border-dashed border-slate-200 p-4 text-center text-xs text-slate-400">
                No line alignments recorded.
              </p>
            ) : (
              detail.line_alignments.map((al, i) => {
                const isSelected = selectedAlign === al;
                return (
                  <button
                    key={`${al.inv_line_id}-${i}`}
                    onClick={() => {
                      setSelectedDisc(null);
                      setSelectedAlign(al);
                    }}
                    className={`w-full rounded-xl border p-3.5 text-left transition-all duration-200 ease-out ${
                      isSelected
                        ? "border-blue-500 bg-blue-50/40 ring-2 ring-blue-500/15"
                        : "border-slate-200/80 bg-slate-50/60 hover:border-blue-300 hover:bg-blue-50/30"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-slate-900">
                        {al.inv_description}
                      </span>
                      <span className="rounded-full border border-blue-200/80 bg-blue-50 px-2 py-0.5 font-mono text-[10px] font-semibold text-blue-700 tabular-nums">
                        {(Number(al.alignment_confidence) * 100).toFixed(0)}% Match
                      </span>
                    </div>
                    <p className="mt-1 text-[11px] leading-relaxed text-slate-600">
                      {al.alignment_reasoning}
                    </p>
                    {al.uom_conversion_note && (
                      <p className="mt-1.5 rounded-md border border-emerald-200/70 bg-emerald-50/70 px-2 py-1 text-[11px] font-medium text-emerald-800">
                        UOM: {al.uom_conversion_note}
                      </p>
                    )}
                    <div className="mt-2.5 grid grid-cols-5 gap-1.5 border-t border-slate-200/60 pt-2 font-mono text-[11px] text-slate-600 tabular-nums">
                      <span>Ord: {Number(al.ordered_qty)}</span>
                      <span className="font-medium text-emerald-700">
                        Acc: {Number(al.accepted_qty)}
                      </span>
                      <span className="font-medium text-rose-700">
                        Rej: {Number(al.rejected_qty)}
                      </span>
                      <span>NetBill: {Number(al.billed_qty)}</span>
                      <span>Cred: {Number(al.credited_qty)}</span>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </div>

        {/* Immutable Case Audit Timeline */}
        <div className="rounded-xl border border-slate-200/80 bg-white p-5 shadow-xs">
          <h3 className="text-sm font-semibold tracking-tight text-slate-900">
            Immutable Case Audit Trail ({detail.audit_events.length})
          </h3>
          <div className="mt-3.5 max-h-[380px] overflow-y-auto pr-1">
            <div className="relative space-y-2.5 pl-4 before:absolute before:left-[5px] before:top-2 before:bottom-2 before:w-px before:bg-slate-200">
              {detail.audit_events.map((ev) => (
                <div key={ev.id} className="relative">
                  <span className="absolute -left-4 top-3 h-2 w-2 rounded-full border-2 border-white bg-slate-400 ring-1 ring-slate-300" />
                  <div className="rounded-lg border border-slate-200/80 bg-slate-50/60 p-3 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-[11px] font-semibold text-slate-900">
                        {ev.step_name}
                      </span>
                      <span className="font-mono text-[10px] text-slate-500 tabular-nums">
                        {ev.actor} • {ev.duration_ms}ms
                      </span>
                    </div>
                    <p className="mt-1 text-[11px] leading-relaxed text-slate-600">
                      {ev.message}
                    </p>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

export default function CaseInspectorPage() {
  return (
    <Suspense
      fallback={
        <div className="rounded-xl border border-slate-200/80 bg-white p-12 text-center text-sm text-slate-500 shadow-xs">
          Loading Split-Screen Visual Evidence Inspector...
        </div>
      }
    >
      <CaseInspectorContent />
    </Suspense>
  );
}
