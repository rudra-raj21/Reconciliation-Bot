"use client";

import { useEffect, useRef, useState } from "react";
import { FileText, ZoomIn, ZoomOut } from "lucide-react";
import { API_BASE } from "@/lib/api";
import type { BBox, LinkedDocument } from "@/lib/types";

interface DocumentCanvasProps {
  doc: LinkedDocument | null;
  accentColor: "blue" | "green" | "red";
  activeBBox?: BBox | null;
  activeLabel?: string;
  emptyText: string;
}

const COLOR_STYLES = {
  blue: {
    topBar: "bg-blue-600",
    stroke: "#2563eb",
    fill: "rgba(37, 99, 235, 0.14)",
    passiveStroke: "rgba(37, 99, 235, 0.28)",
    typePill: "border-blue-200/80 bg-blue-50 text-blue-700",
    badge: "bg-blue-600 text-white",
  },
  green: {
    topBar: "bg-emerald-600",
    stroke: "#059669",
    fill: "rgba(5, 150, 105, 0.14)",
    passiveStroke: "rgba(5, 150, 105, 0.28)",
    typePill: "border-emerald-200/80 bg-emerald-50 text-emerald-700",
    badge: "bg-emerald-600 text-white",
  },
  red: {
    topBar: "bg-rose-600",
    stroke: "#e11d48",
    fill: "rgba(225, 29, 72, 0.14)",
    passiveStroke: "rgba(225, 29, 72, 0.26)",
    typePill: "border-rose-200/80 bg-rose-50 text-rose-700",
    badge: "bg-rose-600 text-white",
  },
};

export function DocumentCanvas({
  doc,
  accentColor,
  activeBBox,
  activeLabel,
  emptyText,
}: DocumentCanvasProps) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const [zoom, setZoom] = useState(1.0);
  const [dims, setDims] = useState<{ width: number; height: number }>({
    width: 480,
    height: 620,
  });
  const [pdfError, setPdfError] = useState<string | null>(null);
  const styles = COLOR_STYLES[accentColor];

  const isPdf = doc?.mime_type === "application/pdf";
  const fileUrl = doc ? `${API_BASE}${doc.file_url}` : "";

  // Dynamically load pdfjs-dist strictly client-side inside useEffect (SSR-safe)
  useEffect(() => {
    if (!doc || !isPdf) return;
    let cancelled = false;
    setPdfError(null);

    async function renderPdf() {
      try {
        const pdfjsLib = await import("pdfjs-dist");
        pdfjsLib.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";

        const loadingTask = pdfjsLib.getDocument(fileUrl);
        const pdf = await loadingTask.promise;
        if (cancelled) return;

        const targetPage = Math.min(
          pdf.numPages,
          Math.max(1, activeBBox?.page_number || 1)
        );
        const page = await pdf.getPage(targetPage);
        if (cancelled) return;

        const viewport = page.getViewport({ scale: 1.35 * zoom });
        const canvas = canvasRef.current;
        if (!canvas) return;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;

        canvas.width = viewport.width;
        canvas.height = viewport.height;
        setDims({ width: viewport.width, height: viewport.height });

        await page.render({ canvasContext: ctx, viewport }).promise;
      } catch (err) {
        if (!cancelled) {
          setPdfError(err instanceof Error ? err.message : "PDF render failed");
        }
      }
    }

    void renderPdf();
    return () => {
      cancelled = true;
    };
  }, [doc, isPdf, fileUrl, zoom, activeBBox?.page_number]);

  // Auto-scroll to highlighted ymin position
  useEffect(() => {
    if (!activeBBox || !scrollRef.current) return;
    const container = scrollRef.current;
    const targetTop = Math.max(0, activeBBox.ymin * dims.height - 90);
    container.scrollTo({ top: targetTop, behavior: "smooth" });
  }, [activeBBox, dims.height]);

  if (!doc) {
    return (
      <div className="flex h-[560px] flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-slate-200/90 bg-slate-50/60 p-6 text-center">
        <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-slate-200/80 bg-white text-slate-400 shadow-xs">
          <FileText className="h-4 w-4" />
        </div>
        <p className="max-w-[220px] text-xs font-medium text-slate-500">
          {emptyText}
        </p>
      </div>
    );
  }

  const passiveBoxes: BBox[] = doc.lines
    .map((ln) => ln.bbox)
    .filter((b): b is BBox => Boolean(b && "ymin" in b));

  return (
    <div className="flex flex-col overflow-hidden rounded-xl border border-slate-200/80 bg-white shadow-xs">
      {/* Slim Top Accent Stripe */}
      <div className={`h-0.5 w-full ${styles.topBar}`} />

      {/* Crisp Document Header */}
      <div className="flex items-center justify-between gap-2 border-b border-slate-100 bg-white px-3.5 py-2.5">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span
              className={`rounded-md border px-1.5 py-0.5 text-[10px] font-semibold tracking-tight ${styles.typePill}`}
            >
              {doc.doc_type}
            </span>
            <span className="truncate font-mono text-xs font-semibold text-slate-900">
              {doc.doc_number}
            </span>
          </div>
          <div className="mt-1 flex items-center gap-2 text-[11px] text-slate-500 tabular-nums">
            <span>
              Total:{" "}
              <span className="font-mono font-medium text-slate-700">
                ${Number(doc.grand_total).toLocaleString()}
              </span>
            </span>
            <span className="text-slate-300">•</span>
            <span>
              Conf{" "}
              <span className="font-mono font-medium text-slate-700">
                {(Number(doc.avg_confidence) * 100).toFixed(0)}%
              </span>
            </span>
          </div>
        </div>

        {/* Compact Zoom Controls */}
        <div className="flex shrink-0 items-center gap-0.5 rounded-lg border border-slate-200/80 bg-slate-50/70 p-0.5">
          <button
            onClick={() => setZoom((z) => Math.max(0.75, +(z - 0.15).toFixed(2)))}
            className="rounded-md p-1 text-slate-600 transition-colors hover:bg-white hover:text-slate-900 active:scale-[0.97]"
            title="Zoom out"
          >
            <ZoomOut className="h-3.5 w-3.5" />
          </button>
          <span className="w-10 text-center font-mono text-[10px] font-medium text-slate-600 tabular-nums">
            {Math.round(zoom * 100)}%
          </span>
          <button
            onClick={() => setZoom((z) => Math.min(2.0, +(z + 0.15).toFixed(2)))}
            className="rounded-md p-1 text-slate-600 transition-colors hover:bg-white hover:text-slate-900 active:scale-[0.97]"
            title="Zoom in"
          >
            <ZoomIn className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Document Rendering Viewport */}
      <div
        ref={scrollRef}
        className="relative h-[508px] overflow-auto bg-slate-100/80 p-4"
      >
        {pdfError ? (
          <div className="rounded-lg border border-rose-200 bg-rose-50 p-4 text-xs font-medium text-rose-700">
            {pdfError}
          </div>
        ) : (
          <div
            className="relative mx-auto overflow-hidden rounded-sm bg-white shadow-md ring-1 ring-slate-900/5"
            style={{ width: dims.width, height: isPdf ? dims.height : "auto" }}
          >
            {isPdf ? (
              <canvas ref={canvasRef} className="block bg-white" />
            ) : (
              <img
                ref={imgRef}
                src={fileUrl}
                alt={doc.doc_number}
                onLoad={(e) => {
                  const el = e.currentTarget;
                  const baseW = 460 * zoom;
                  const ratio = el.naturalHeight / Math.max(1, el.naturalWidth);
                  setDims({ width: baseW, height: baseW * ratio });
                }}
                style={{ width: 460 * zoom }}
                className="block bg-white"
              />
            )}

            <svg
              viewBox="0 0 1 1"
              preserveAspectRatio="none"
              className="pointer-events-none absolute inset-0 h-full w-full"
            >
              {passiveBoxes.map((b, idx) => (
                <rect
                  key={`p-${idx}`}
                  x={b.xmin}
                  y={b.ymin}
                  width={Math.max(0.005, b.xmax - b.xmin)}
                  height={Math.max(0.005, b.ymax - b.ymin)}
                  fill="transparent"
                  stroke={styles.passiveStroke}
                  strokeWidth={0.0025}
                  strokeDasharray="0.008 0.006"
                />
              ))}

              {activeBBox && (
                <>
                  <rect
                    x={Math.max(0, activeBBox.xmin - 0.004)}
                    y={Math.max(0, activeBBox.ymin - 0.004)}
                    width={Math.min(1, Math.max(0.01, activeBBox.xmax - activeBBox.xmin) + 0.008)}
                    height={Math.min(1, Math.max(0.01, activeBBox.ymax - activeBBox.ymin) + 0.008)}
                    fill="transparent"
                    stroke={styles.stroke}
                    strokeOpacity={0.22}
                    strokeWidth={0.014}
                  />
                  <rect
                    x={activeBBox.xmin}
                    y={activeBBox.ymin}
                    width={Math.max(0.01, activeBBox.xmax - activeBBox.xmin)}
                    height={Math.max(0.01, activeBBox.ymax - activeBBox.ymin)}
                    fill={styles.fill}
                    stroke={styles.stroke}
                    strokeWidth={0.006}
                  />
                </>
              )}
            </svg>

            {activeBBox && activeLabel && (
              <div
                style={{
                  top: `${Math.max(0.5, activeBBox.ymin * 100 - 4.2)}%`,
                  left: `${activeBBox.xmin * 100}%`,
                }}
                className={`pointer-events-none absolute z-10 rounded-md px-2 py-0.5 text-[10px] font-semibold tracking-tight shadow-sm ring-1 ring-white/40 ${styles.badge}`}
              >
                {activeLabel}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
