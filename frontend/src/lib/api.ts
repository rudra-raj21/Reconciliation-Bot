import type {
  AiModeConfig,
  AuditEventItem,
  BoardroomBriefPayload,
  CaseDetail,
  CaseSummary,
  CommsSettings,
  CommsThreadItem,
  DiscountQueueItem,
  DocumentListItem,
  GlEntryItem,
  HarvestedEmailItem,
  InboxMessageItem,
  PolicyItem,
  RoiMetrics,
  UploadedDocResult,
  VendorRiskItem,
  WarehouseMagicContext,
} from "./types";

export const API_BASE = (
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
).replace(/\/$/, "");

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    cache: "no-store",
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(text || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getRoi: () => request<RoiMetrics>("/api/v1/analytics/roi"),
  listCases: (status?: string) =>
    request<{ cases: CaseSummary[] }>(
      `/api/v1/cases${status ? `?status=${encodeURIComponent(status)}` : ""}`
    ),
  getCaseDetail: (id: number | string) =>
    request<CaseDetail>(`/api/v1/cases/${id}`),
  overrideCase: (id: number | string, reason: string, approver = "AP Controller") =>
    request<CaseSummary>(`/api/v1/cases/${id}/override`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason, approver }),
    }),
  requestCreditNote: (id: number | string) =>
    request<{ case_id: number; status: string; message_id: number }>(
      `/api/v1/cases/${id}/request-credit-note`,
      { method: "POST" }
    ),
  rejectCase: (id: number | string, reason: string) =>
    request<CaseSummary>(`/api/v1/cases/${id}/reject`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason }),
    }),
  listDocuments: (docType?: "PO" | "GRN" | "INVOICE" | "CREDIT_NOTE") =>
    request<{ documents: DocumentListItem[] }>(
      `/api/v1/documents${docType ? `?doc_type=${docType}` : ""}`
    ),
  manualLinkDocument: (
    caseId: number | string,
    documentId: number,
    role: "PO" | "GRN"
  ) =>
    request<CaseDetail>(`/api/v1/cases/${caseId}/link-document`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ document_id: documentId, role }),
    }),
  uploadDocuments: async (files: File[]) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    return request<{ uploaded: UploadedDocResult[] }>("/api/v1/documents/upload", {
      method: "POST",
      body: form,
    });
  },
  getAiMode: () => request<AiModeConfig>("/api/v1/config/ai-mode"),
  setAiMode: (demoMockAi: boolean) =>
    request<AiModeConfig>("/api/v1/config/ai-mode", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ demo_mock_ai: demoMockAi }),
    }),
  ingestErpFeed: (rawText: string, format: "json" | "csv") =>
    request<{ ingested_count: number }>("/api/v1/ingest/erp-feed", {
      method: "POST",
      headers: {
        "Content-Type": format === "csv" ? "text/csv" : "application/json",
      },
      body: rawText,
    }),
  runDemoBatch: () =>
    request<{ scenarios: Record<string, unknown[]>; roi: RoiMetrics }>(
      "/api/v1/demo/run-batch",
      { method: "POST" }
    ),
  runDemoScenario: (scenarioId: string) =>
    request<{ scenario_id: string; cases: unknown[]; roi: RoiMetrics }>(
      `/api/v1/demo/run/${scenarioId}`,
      { method: "POST" }
    ),
  resetDemo: () =>
    request<{ status: string; roi: RoiMetrics }>("/api/v1/demo/reset", {
      method: "POST",
    }),
  listAuditEvents: (limit = 80) =>
    request<{ events: AuditEventItem[] }>(`/api/v1/audit-events?limit=${limit}`),
  listInboxMessages: (caseId?: number) =>
    request<{ messages: InboxMessageItem[] }>(
      `/api/v1/comms/messages${caseId ? `?case_id=${caseId}` : ""}`
    ),
  listCommsThreads: () =>
    request<{ threads: CommsThreadItem[] }>("/api/v1/comms/threads"),
  sendCaseMessage: async (
    caseId: number | string,
    payload: {
      message_id?: number | null;
      subject?: string;
      body?: string;
      recipient_address?: string;
      recipient_type?: "VENDOR" | "WAREHOUSE";
      channel?: "EMAIL" | "SLACK";
      file?: File | null;
    }
  ) => {
    if (payload.file) {
      const form = new FormData();
      if (payload.message_id != null) form.append("message_id", String(payload.message_id));
      if (payload.subject) form.append("subject", payload.subject);
      if (payload.body) form.append("body", payload.body);
      if (payload.recipient_address) form.append("recipient_address", payload.recipient_address);
      if (payload.recipient_type) form.append("recipient_type", payload.recipient_type);
      if (payload.channel) form.append("channel", payload.channel);
      form.append("file", payload.file);
      return request<{ message: InboxMessageItem; delivery_error?: string | null }>(`/api/v1/comms/cases/${caseId}/send`, {
        method: "POST",
        body: form,
      });
    }
    return request<{ message: InboxMessageItem; delivery_error?: string | null }>(`/api/v1/comms/cases/${caseId}/send`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },
  sendTestEmail: (toEmail?: string) =>
    request<{
      ok: boolean;
      message?: string;
      error?: string;
      to?: string;
      reply_to?: string;
    }>("/api/v1/comms/test-email", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(toEmail ? { to_email: toEmail } : {}),
    }),
  syncInbox: () =>
    request<{
      ok: boolean;
      imap_configured: boolean;
      error?: string;
      case_replies: number;
      harvested_emails: number;
      harvested_documents: number;
      ignored: number;
    }>("/api/v1/comms/sync-inbox", { method: "POST" }),
  listHarvestedEmails: (limit = 40) =>
    request<{ harvested_emails: HarvestedEmailItem[] }>(
      `/api/v1/comms/harvested-emails?limit=${limit}`
    ),
  simulateMultiEmailBatch: () =>
    request<{
      batch_code: string;
      harvested_email_count: number;
      skipped_duplicate_emails: number;
      documents: Array<{
        document_id: number;
        filename: string;
        doc_type: string;
        doc_number: string;
        po_number: string | null;
        vendor_name: string;
        ingestion_channel: string;
        duplicate: boolean;
        case_id: number | null;
        case_number: string | null;
        case_status: string | null;
        sender: string;
        subject: string;
      }>;
      cases: Array<{
        id: number;
        case_number: string;
        status: string;
        net_payable_amount: string;
      }>;
    }>("/api/v1/comms/simulate-multi-email-batch", { method: "POST" }),
  simulateInboundReply: (
    caseId: number | string,
    payload: {
      sender_type: "VENDOR" | "WAREHOUSE";
      body: string;
      subject?: string;
    }
  ) =>
    request<{
      message_id: number;
      case_id: number;
      case_number: string;
      case_status: string;
      net_payable_amount: string;
      detected_intent: string;
      intent_confidence: string;
      intent_summary: string;
    }>(`/api/v1/comms/cases/${caseId}/simulate-inbound-reply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  runSlaCheck: () =>
    request<{
      checked_count: number;
      escalated_count: number;
      escalations: Array<{
        case_id: number;
        case_number: string;
        urgent_discount: boolean;
        escalation_count: number;
      }>;
    }>("/api/v1/comms/run-sla-check", { method: "POST" }),
  getCommsSettings: () => request<CommsSettings>("/api/v1/comms/settings"),
  updateCommsSettings: (payload: {
    sandbox_recipient_email?: string;
    smtp_host?: string;
    smtp_port?: number;
    smtp_user?: string;
    smtp_pass?: string;
    smtp_from?: string;
    imap_host?: string;
    imap_port?: number;
    imap_user?: string;
    imap_pass?: string;
    imap_poll_interval_sec?: number;
    slack_webhook_url?: string;
    auto_send_dispute_threshold_dec?: string;
    app_public_url?: string;
  }) =>
    request<CommsSettings>("/api/v1/comms/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  getWarehouseMagic: (token: string) =>
    request<WarehouseMagicContext>(`/api/v1/warehouse/magic/${token}`),
  submitWarehouseMagic: async (
    token: string,
    payload: {
      inspector_name: string;
      notes?: string;
      lines: Array<{
        line_id: number;
        sku?: string | null;
        description: string;
        accepted_qty: number;
        rejected_qty: number;
        rejection_reason?: string;
        uom?: string;
      }>;
      delivery_slip?: File | null;
    }
  ) => {
    if (payload.delivery_slip) {
      const form = new FormData();
      form.append("inspector_name", payload.inspector_name);
      if (payload.notes) form.append("notes", payload.notes);
      form.append("lines_json", JSON.stringify(payload.lines));
      form.append("delivery_slip", payload.delivery_slip);
      return request<{
        case_id: number;
        case_number: string;
        status: string;
        grn_document_id: number;
        grn_number: string;
        net_payable_amount: string;
      }>(`/api/v1/warehouse/magic/${token}`, {
        method: "POST",
        body: form,
      });
    }
    return request<{
      case_id: number;
      case_number: string;
      status: string;
      grn_document_id: number;
      grn_number: string;
      net_payable_amount: string;
    }>(`/api/v1/warehouse/magic/${token}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        inspector_name: payload.inspector_name,
        notes: payload.notes,
        lines: payload.lines,
      }),
    });
  },
  simulateVendorReply: (caseId: number | string) =>
    request<{
      case_id: number;
      case_number: string;
      status: string;
      credit_note_document_id: number;
      credit_note_number: string;
      credit_amount: string;
      net_payable_amount: string;
    }>(`/api/v1/comms/cases/${caseId}/simulate-vendor-reply`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    }),
  listPolicies: () => request<{ policies: PolicyItem[] }>("/api/v1/policies"),
  compilePolicy: (naturalLanguageRule: string, name?: string) =>
    request<{
      name: string;
      natural_language_rule: string;
      compiled_rule_json: PolicyItem["compiled_rule_json"];
    }>("/api/v1/policies/compile", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ natural_language_rule: naturalLanguageRule, name }),
    }),
  createPolicy: (payload: {
    name: string;
    natural_language_rule: string;
    compiled_rule_json: PolicyItem["compiled_rule_json"];
  }) =>
    request<PolicyItem>("/api/v1/policies", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  togglePolicy: (id: number) =>
    request<PolicyItem>(`/api/v1/policies/${id}/toggle`, { method: "PATCH" }),
  reEvaluatePolicies: (includeApproved = true) =>
    request<{
      evaluated_count: number;
      promoted_to_approved: Array<{
        case_id: number;
        case_number: string;
        from_state: string;
        to_state: string;
        net_payable: string;
      }>;
      demoted_to_quarantined: Array<{
        case_id: number;
        case_number: string;
        from_state: string;
        to_state: string;
        net_payable: string;
        reason?: string;
      }>;
      unchanged_count: number;
      flipped_count: number;
      flipped_cases: Array<{
        case_id: number;
        case_number: string;
        from_state: string;
        to_state: string;
        net_payable: string;
      }>;
      skipped_fraud_cases: string[];
    }>("/api/v1/policies/re-evaluate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ include_approved: includeApproved }),
    }),
  getDiscountOptimizer: () =>
    request<{ items: DiscountQueueItem[] }>("/api/v1/treasury/discount-optimizer"),
  listVendors: () =>
    request<{ vendors: VendorRiskItem[] }>("/api/v1/analytics/vendors"),
  listGlEntries: () =>
    request<{ entries: GlEntryItem[] }>("/api/v1/erp/gl-entries"),
  getBoardroomBrief: () =>
    request<BoardroomBriefPayload>("/api/v1/reports/boardroom-brief?format=json"),
  emailBoardroomBrief: (recipientEmail?: string) =>
    request<{
      ok: boolean;
      recipient?: string;
      delivery_mode?: string;
      filename?: string;
      message?: string;
      error?: string;
    }>("/api/v1/reports/boardroom-brief/email", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(recipientEmail ? { recipient_email: recipientEmail } : {}),
    }),
};
