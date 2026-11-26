"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { CheckCircle2, FileUp, Mail, RefreshCw, Send, Sparkles } from "lucide-react";
import { api } from "@/lib/api";
import { useLiveStream } from "@/lib/sse";
import type { CommsSettings, UploadedDocResult } from "@/lib/types";

interface HarvestDisplayItem extends UploadedDocResult {
  channel?: string;
  sender?: string;
  subject?: string;
}

export function IngestDropzone({ onUploaded }: { onUploaded: () => void }) {
  const inputRef = useRef<HTMLInputElement>(null);
  const { refreshRoi, lastUpdateTick } = useLiveStream();
  const [dragging, setDragging] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [uploadedItems, setUploadedItems] = useState<HarvestDisplayItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [showErp, setShowErp] = useState(false);
  const [erpText, setErpText] = useState("");
  const [commsSettings, setCommsSettings] = useState<CommsSettings | null>(null);

  useEffect(() => {
    api
      .getCommsSettings()
      .then((s) => setCommsSettings(s))
      .catch(() => {});
  }, [lastUpdateTick]);

  const handleFiles = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    setError(null);
    setUploading(true);
    setUploadedItems([]);
    setStatusMsg(`Extracting & reconciling ${fileList.length} file(s) in dependency order...`);
    try {
      const res = await api.uploadDocuments(Array.from(fileList));
      setUploadedItems(res.uploaded.map((u) => ({ ...u, channel: "MANUAL_UPLOAD" })));
      setStatusMsg(
        `Processed ${res.uploaded.length} document(s) via Manual Upload (PO → GRN → Invoice → Credit Note).`
      );
      onUploaded();
      await refreshRoi();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
      setStatusMsg(null);
    } finally {
      setUploading(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  };

  const handleSyncInbox = async () => {
    setError(null);
    setUploading(true);
    setStatusMsg("Polling IMAP inbox for incoming PO/GRN/Invoice emails...");
    try {
      const res = await api.syncInbox();
      if (!res.ok) {
        setError(res.error || "IMAP sync failed");
        setStatusMsg(null);
      } else {
        setStatusMsg(
          `Email Listener synced: ${res.harvested_emails} email(s) harvested (${res.harvested_documents} docs), ${res.case_replies} case reply(ies).`
        );
        onUploaded();
        await refreshRoi();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Inbox sync failed");
      setStatusMsg(null);
    } finally {
      setUploading(false);
    }
  };

  const handleSimulate3Emails = async () => {
    setError(null);
    setUploading(true);
    setUploadedItems([]);
    setStatusMsg("Harvesting 3 separate emails (Invoice, GRN, PO in reverse order)...");
    try {
      const res = await api.simulateMultiEmailBatch();
      setUploadedItems(
        res.documents.map((d) => ({
          filename: d.filename,
          document_id: d.document_id,
          doc_type: d.doc_type,
          doc_number: d.doc_number,
          po_number: d.po_number,
          vendor_name: d.vendor_name,
          line_items_count: 1,
          avg_confidence: "1.000",
          sha256_hash: "",
          duplicate: d.duplicate,
          message: `Harvested from ${d.sender}: ${d.subject}`,
          cases:
            d.case_id && d.case_number
              ? [{ id: d.case_id, case_number: d.case_number, status: d.case_status || "AUTO_APPROVED" }]
              : [],
          channel: d.ingestion_channel || "EMAIL_AUTO",
          sender: d.sender,
          subject: d.subject,
        }))
      );
      setStatusMsg(
        `Harvested ${res.harvested_email_count} separate emails -> sorted PO → GRN → Invoice -> ${res.cases
          .map((c) => `${c.case_number} (${c.status})`)
          .join(", ")}.`
      );
      onUploaded();
      await refreshRoi();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Multi-email simulation failed");
      setStatusMsg(null);
    } finally {
      setUploading(false);
    }
  };

  const submitErp = async () => {
    if (!erpText.trim()) return;
    setError(null);
    try {
      const fmt =
        erpText.trim().startsWith("[") || erpText.trim().startsWith("{")
          ? "json"
          : "csv";
      const res = await api.ingestErpFeed(erpText, fmt);
      setStatusMsg(`Imported ${res.ingested_count} ERP record(s).`);
      setErpText("");
      setShowErp(false);
      onUploaded();
      await refreshRoi();
    } catch (err) {
      setError(err instanceof Error ? err.message : "ERP import failed");
    }
  };

  return (
    <div className="rounded-xl border border-slate-200/80 bg-white p-4 shadow-[0_1px_3px_rgba(15,23,42,0.03),0_1px_2px_rgba(15,23,42,0.02)]">
      <div className="flex items-center justify-between gap-2">
        <span className="font-display text-sm font-semibold tracking-tight text-slate-900">
          Multi-Channel Ingestion
        </span>
        <button
          onClick={() => setShowErp((v) => !v)}
          className="text-xs font-medium text-blue-600 transition-colors hover:text-blue-700 hover:underline"
        >
          {showErp ? "Hide ERP JSON/CSV" : "ERP JSON/CSV Import"}
        </button>
      </div>

      {/* Dual-Mode Channels + Extractor Engine */}
      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200/80 bg-slate-50/70 px-3 py-1.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-[10px] font-semibold text-slate-700">
            Manual File Upload
          </span>
          <span className="text-[10px] text-slate-300">+</span>
          <span
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-semibold ${
              commsSettings?.imap_configured
                ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                : "border-blue-200 bg-blue-50 text-blue-700"
            }`}
          >
            <Mail className="h-2.5 w-2.5" />
            Email Inbox Listener ({commsSettings?.imap_configured ? "IMAP Live" : "Ready"})
          </span>
        </div>
        <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200/80 bg-white px-2.5 py-0.5 text-[11px] font-semibold text-slate-800 shadow-2xs">
          <span className="relative flex h-2 w-2 items-center justify-center">
            <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
            <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-emerald-500" />
          </span>
          Live Gemini 3.8 Flash
        </span>
      </div>

      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          void handleFiles(e.dataTransfer.files);
        }}
        onClick={() => inputRef.current?.click()}
        className={`mt-3 flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-4 py-5 text-center transition-all duration-200 ease-out ${
          dragging
            ? "border-blue-500 bg-blue-50/60"
            : "border-slate-300/90 bg-slate-50/60 hover:border-blue-500/80 hover:bg-blue-50/30"
        }`}
      >
        <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-white text-blue-600 shadow-xs ring-1 ring-slate-200/80">
          <FileUp className="h-5 w-5" />
        </div>
        <p className="mt-2 text-xs font-semibold text-slate-800">
          {uploading
            ? "Extracting & matching documents..."
            : "Drop custom PO, GRN, Credit Note, or Invoice PDFs/images (batch supported)"}
        </p>
        <p className="mt-0.5 text-[11px] text-slate-400">
          SHA-256 hashed • Auto-sorted PO → GRN → Invoice → Credit Note
        </p>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept=".pdf,application/pdf,.png,.jpg,.jpeg,.json"
          className="hidden"
          onChange={(e) => void handleFiles(e.target.files)}
        />
      </div>

      {/* Autonomous Email Inbox Actions */}
      <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200/80 bg-slate-50/70 p-2">
        <button
          type="button"
          onClick={() => void handleSyncInbox()}
          disabled={uploading}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
        >
          <RefreshCw className={`h-3 w-3 ${uploading ? "animate-spin" : ""}`} />
          Sync Inbox Now
        </button>
        <button
          type="button"
          onClick={() => void handleSimulate3Emails()}
          disabled={uploading}
          className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-2.5 py-1.5 text-[11px] font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
        >
          <Sparkles className="h-3 w-3 text-blue-400" />
          Ingest 3 Separate Emails (PO + GRN + Invoice)
        </button>
      </div>

      {showErp && (
        <div className="mt-3 space-y-2">
          <textarea
            value={erpText}
            onChange={(e) => setErpText(e.target.value)}
            placeholder="Paste JSON array or CSV rows (doc_type,doc_number,po_number,vendor_name,...)"
            rows={4}
            className="w-full rounded-lg border border-slate-200 bg-slate-50/60 p-2.5 font-mono text-xs text-slate-800 focus:border-blue-500 focus:bg-white focus:outline-none"
          />
          <button
            onClick={submitErp}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-1.5 text-xs font-semibold text-white transition-all duration-200 hover:bg-slate-800 active:scale-[0.99]"
          >
            <Send className="h-3.5 w-3.5" />
            Import ERP Feed
          </button>
        </div>
      )}

      {statusMsg && (
        <p className="mt-2.5 flex items-center gap-1.5 text-xs font-medium text-emerald-700">
          <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
          {statusMsg}
        </p>
      )}

      {uploadedItems.length > 0 && (
        <div className="mt-3 rounded-xl border border-slate-200/80 bg-slate-50/70 p-3">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-600">
              Ingestion Summary Card ({uploadedItems.length})
            </span>
            <span className="text-[10px] text-slate-400">
              Sorted PO → GRN → Invoice → Credit Note
            </span>
          </div>
          <div className="space-y-2">
            {uploadedItems.map((it) => (
              <div
                key={`${it.document_id}-${it.filename}`}
                className="rounded-lg border border-slate-200/80 bg-white p-2.5 text-[11px] shadow-2xs transition-all duration-200 hover:border-slate-300"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <span className="rounded-md bg-slate-900 px-1.5 py-0.5 font-mono text-[10px] font-bold text-white">
                      {it.doc_type}
                    </span>
                    <span className="truncate font-mono font-semibold text-slate-900 tabular-nums">
                      {it.doc_number}
                    </span>
                    {it.channel && (
                      <span
                        className={`rounded-full border px-2 py-0.5 text-[9px] font-semibold ${
                          it.channel === "EMAIL_AUTO"
                            ? "border-blue-200 bg-blue-50 text-blue-700"
                            : "border-slate-200 bg-slate-50 text-slate-600"
                        }`}
                      >
                        {it.channel === "EMAIL_AUTO" ? "Auto-Email" : "Manual"}
                      </span>
                    )}
                    {it.duplicate && (
                      <span className="rounded-full border border-amber-200/80 bg-amber-50 px-2 py-0.5 text-[10px] font-semibold text-amber-700">
                        Duplicate
                      </span>
                    )}
                  </div>
                  {it.cases.length > 0 && (
                    <Link
                      href={`/cases/${it.cases[0].id}`}
                      className="shrink-0 rounded-md bg-blue-600 px-2 py-0.5 font-mono text-[10px] font-semibold text-white transition-colors hover:bg-blue-700"
                    >
                      {it.cases[0].case_number} • {it.cases[0].status}
                    </Link>
                  )}
                </div>
                <div className="mt-1.5 grid grid-cols-2 gap-x-2 gap-y-0.5 text-[10px] text-slate-600">
                  <span className="truncate">
                    <strong className="text-slate-700">Vendor:</strong> {it.vendor_name}
                  </span>
                  <span className="truncate font-mono tabular-nums">
                    <strong className="font-sans text-slate-700">PO Ref:</strong> {it.po_number || "None"}
                  </span>
                  {it.sender && (
                    <span className="col-span-2 truncate font-mono text-slate-500">
                      <strong className="font-sans text-slate-700">From:</strong> {it.sender} • {it.subject}
                    </span>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {error && (
        <p className="mt-2 rounded-lg border border-rose-200/80 bg-rose-50/90 px-3 py-1.5 text-xs font-medium text-rose-700">
          {error}
        </p>
      )}
    </div>
  );
}
