"use client";

import { useState } from "react";
import type { BBox, CaseDetail, DiscrepancyItem, LineAlignmentItem } from "@/lib/types";
import { DocumentCanvas } from "./DocumentCanvas";

interface SplitEvidenceViewerProps {
  detail: CaseDetail;
  selectedDiscrepancy: DiscrepancyItem | null;
  selectedAlignment: LineAlignmentItem | null;
}

export function SplitEvidenceViewer({
  detail,
  selectedDiscrepancy,
  selectedAlignment,
}: SplitEvidenceViewerProps) {
  const [pane3Mode, setPane3Mode] = useState<"INVOICE" | "CREDIT_NOTE">("INVOICE");
  const poDoc = detail.documents.PO[0] ?? null;
  const grnDoc = detail.documents.GRN[0] ?? null;
  const invDoc = detail.documents.INVOICE[0] ?? null;
  const cnDocs = detail.documents.CREDIT_NOTE || [];
  const activePane3Doc =
    pane3Mode === "CREDIT_NOTE" && cnDocs.length > 0 ? cnDocs[0] : invDoc;

  const findLineBBox = (doc: typeof poDoc, lineId: number | null): BBox | null => {
    if (!doc || !lineId) return null;
    const line = doc.lines.find((l) => l.id === lineId);
    return line?.bbox && "ymin" in line.bbox ? (line.bbox as BBox) : null;
  };

  const poBBox =
    selectedDiscrepancy?.po_bbox ??
    (selectedAlignment ? findLineBBox(poDoc, selectedAlignment.po_line_id) : null);

  const grnBBox =
    selectedDiscrepancy?.grn_bbox ??
    (selectedAlignment ? findLineBBox(grnDoc, selectedAlignment.grn_line_id) : null);

  const pane3BBox =
    pane3Mode === "CREDIT_NOTE" && activePane3Doc?.lines[0]?.bbox && "ymin" in activePane3Doc.lines[0].bbox
      ? (activePane3Doc.lines[0].bbox as BBox)
      : selectedDiscrepancy?.invoice_bbox ??
        (selectedAlignment ? findLineBBox(invDoc, selectedAlignment.inv_line_id) : null);

  return (
    <div className="space-y-3">
      {cnDocs.length > 0 && (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <span className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
            Pane 3 Document
          </span>
          <div className="inline-flex items-center rounded-lg border border-slate-200/80 bg-slate-100/80 p-1">
            <button
              onClick={() => setPane3Mode("INVOICE")}
              className={`rounded-md px-3 py-1 text-xs font-medium transition-all duration-200 ease-out active:scale-[0.99] ${
                pane3Mode === "INVOICE"
                  ? "bg-white text-rose-700 shadow-xs ring-1 ring-slate-900/5 font-semibold"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Invoice ({invDoc?.doc_number})
            </button>
            <button
              onClick={() => setPane3Mode("CREDIT_NOTE")}
              className={`rounded-md px-3 py-1 text-xs font-medium transition-all duration-200 ease-out active:scale-[0.99] ${
                pane3Mode === "CREDIT_NOTE"
                  ? "bg-white text-emerald-700 shadow-xs ring-1 ring-slate-900/5 font-semibold"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Credit Note ({cnDocs[0].doc_number})
            </button>
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <DocumentCanvas
          doc={poDoc}
          accentColor="blue"
          activeBBox={poBBox}
          activeLabel={selectedDiscrepancy ? "PO Reference" : "PO Line"}
          emptyText="No Purchase Order linked yet."
        />
        <DocumentCanvas
          doc={grnDoc}
          accentColor="green"
          activeBBox={grnBBox}
          activeLabel={selectedDiscrepancy ? "GRN Inspection" : "GRN Line"}
          emptyText="Awaiting Warehouse GRN image/PDF."
        />
        <DocumentCanvas
          doc={activePane3Doc}
          accentColor={pane3Mode === "CREDIT_NOTE" ? "green" : "red"}
          activeBBox={pane3BBox}
          activeLabel={
            pane3Mode === "CREDIT_NOTE"
              ? "Credit Note Adjustment"
              : selectedDiscrepancy?.code || "Invoice Line"
          }
          emptyText="No Invoice document found."
        />
      </div>
    </div>
  );
}
