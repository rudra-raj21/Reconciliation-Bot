export interface BBox {
  page_number: number;
  ymin: number;
  xmin: number;
  ymax: number;
  xmax: number;
}

export interface DocumentLine {
  id: number;
  line_index: number;
  sku: string | null;
  description: string;
  quantity: string;
  accepted_quantity: string | null;
  rejected_quantity: string | null;
  rejection_reason: string | null;
  uom_raw: string;
  pack_factor: string;
  normalized_uom: string;
  normalized_qty: string;
  unit_price: string;
  normalized_unit_price: string;
  line_total: string;
  is_surcharge: boolean;
  surcharge_category: string | null;
  confidence: string;
  bbox: BBox | Record<string, never>;
}

export interface LinkedDocument {
  id: number;
  sha256_hash: string;
  doc_type: "PO" | "GRN" | "INVOICE" | "CREDIT_NOTE";
  doc_number: string;
  po_number_ref: string | null;
  vendor_name_raw: string;
  vendor_bank_account_raw: string | null;
  issue_date: string | null;
  due_date: string | null;
  payment_terms: string | null;
  currency: string;
  subtotal: string;
  tax_amount: string;
  surcharge_total: string;
  grand_total: string;
  mime_type: string;
  page_count: number;
  ingestion_channel: string;
  avg_confidence: string;
  file_url: string;
  link_confidence?: string;
  link_reason?: string;
  lines: DocumentLine[];
}

export interface DiscrepancyItem {
  code: string;
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | "LOW";
  title: string;
  explanation: string;
  financial_impact: string;
  po_bbox?: BBox | null;
  grn_bbox?: BBox | null;
  invoice_bbox?: BBox | null;
  po_document_id?: number | null;
  grn_document_id?: number | null;
  invoice_document_id?: number | null;
  metadata?: Record<string, unknown>;
}

export interface LineAlignmentItem {
  po_line_id: number | null;
  grn_line_id: number | null;
  inv_line_id: number;
  sku: string | null;
  po_description: string | null;
  grn_description: string | null;
  inv_description: string;
  alignment_confidence: string;
  alignment_reasoning: string;
  uom_conversion_note: string | null;
  ordered_qty: string;
  accepted_qty: string;
  rejected_qty: string;
  billed_qty: string;
  credited_qty: string;
  po_unit_price: string;
  inv_unit_price: string;
}

export interface CaseSummary {
  id: number;
  case_number: string;
  status: string;
  linking_method: string;
  scenario_tag: string | null;
  invoice_number: string | null;
  po_number: string | null;
  po_number_ref_searched?: string | null;
  vendor_id: number | null;
  vendor_name: string;
  vendor_tier: string;
  vendor_risk_score: string;
  original_billed_total: string;
  credit_adjusted_total: string;
  net_payable_amount: string;
  variance_amount: string;
  overbill_prevented_amount: string;
  fraud_prevented_amount: string;
  discount_eligible_amount: string;
  discount_deadline: string | null;
  annualized_yield_pct: string | null;
  root_cause_summary: string;
  discrepancy_count: number;
  discrepancies: DiscrepancyItem[];
  created_at: string;
  updated_at: string;
}

export interface AuditEventItem {
  id: number;
  case_id?: number | null;
  case_number?: string | null;
  document_id?: number | null;
  step_name: string;
  from_state?: string | null;
  to_state?: string | null;
  actor: string;
  message: string;
  document_sha256?: string | null;
  duration_ms: number;
  created_at?: string;
  timestamp?: string;
}

export interface PoLedgerRow {
  id: number;
  po_line_id: number;
  sku: string | null;
  ordered_qty: string;
  cumulative_received_qty: string;
  cumulative_accepted_qty: string;
  cumulative_rejected_qty: string;
  cumulative_billed_qty: string;
  cumulative_credited_qty: string;
  po_unit_price: string;
}

export interface CaseDetail extends CaseSummary {
  override_reason: string | null;
  vendor: {
    id: number;
    vendor_code: string;
    name: string;
    tier: string;
    bank_account_number: string;
    risk_score: string;
    historical_invoice_count: number;
    historical_discrepancy_count: number;
  } | null;
  documents: {
    PO: LinkedDocument[];
    GRN: LinkedDocument[];
    INVOICE: LinkedDocument[];
    CREDIT_NOTE: LinkedDocument[];
  };
  po_ledger: PoLedgerRow[];
  line_alignments: LineAlignmentItem[];
  gl_entry: {
    journal_number: string;
    debit_account: string;
    credit_account: string;
    amount: string;
    discount_captured: string;
    payment_schedule_date: string | null;
  } | null;
  audit_events: AuditEventItem[];
}

export interface RoiMetrics {
  total_cases: number;
  auto_approved_count: number;
  touchless_rate_pct: number;
  overbilling_prevented: string;
  fraud_prevented: string;
  overbilling_and_fraud_prevented: string;
  discounts_captured: string;
  total_processed_value: string;
  counts_by_status: Record<string, number>;
}

export interface PolicyItem {
  id: number;
  name: string;
  natural_language_rule: string;
  compiled_rule_json: {
    scope: string;
    conditions: Array<{ field: string; op: string; value: unknown }>;
    action: string;
    priority: number;
  };
  is_active: boolean;
  created_by: string;
  created_at: string;
}

export interface EvidenceRowItem {
  sku: string;
  description: string;
  ordered: string;
  accepted: string;
  billed: string;
  variance: string;
}

export interface InboxMessageItem {
  id: number;
  case_id: number;
  case_number: string | null;
  case_status: string | null;
  channel: string;
  direction: "OUTBOUND" | "INBOUND";
  recipient_type: "VENDOR" | "WAREHOUSE";
  recipient_address: string;
  subject: string;
  body: string;
  citations: Record<string, unknown>[];
  evidence_rows?: EvidenceRowItem[];
  attachment_document_id: number | null;
  attachment_doc_type?: string | null;
  attachment_doc_number?: string | null;
  attachment_file_url?: string | null;
  status: string;
  approval_status?: "AUTO_SENT" | "PENDING_APPROVAL" | "APPROVED_SENT" | "REJECTED_DRAFT";
  delivery_mode?: "LIVE_SMTP" | "LIVE_SLACK" | "SANDBOX_REDIRECT" | "SIMULATED";
  message_id_header?: string | null;
  in_reply_to_header?: string | null;
  detected_intent?:
    | "CREDIT_NOTE_PROMISED"
    | "PARTIAL_SHIPMENT_CONFIRMED"
    | "DISPUTE_REJECTED"
    | "BANK_CHANGE_EXPLANATION"
    | "GENERAL_REPLY"
    | null;
  intent_confidence?: string | null;
  intent_summary?: string | null;
  sla_due_at?: string | null;
  escalation_count?: number;
  created_at: string;
}

export interface CommsThreadCaseSummary {
  po_number: string | null;
  grn_numbers: string[];
  invoice_number: string | null;
  credit_note_numbers: string[];
  original_billed_total: string;
  credit_adjusted_total: string;
  net_payable_amount: string;
  variance_amount: string;
  overbill_prevented_amount: string;
  discount_eligible_amount: string;
  discount_deadline: string | null;
  discount_days_remaining: number | null;
  annualized_yield_pct: string | null;
  root_cause_summary: string;
  po_ledger: {
    ordered_qty: string;
    accepted_qty: string;
    rejected_qty: string;
    billed_qty: string;
    credited_qty: string;
  };
  magic_link_url: string | null;
  discrepancies: DiscrepancyItem[];
}

export interface CommsThreadItem {
  case_id: number;
  case_number: string;
  vendor_name: string;
  vendor_email: string;
  vendor_tier: string;
  case_status: string;
  primary_channel: "EMAIL" | "SLACK" | string;
  recipient_type: "VENDOR" | "WAREHOUSE" | string;
  variance_amount: string;
  overbill_prevented_amount: string;
  has_pending_draft: boolean;
  awaiting_reply: boolean;
  is_warehouse: boolean;
  is_resolved: boolean;
  is_sla_overdue: boolean;
  sla_status: "DRAFT_APPROVAL_NEEDED" | "OVERDUE" | "AWAITING" | "REPLIED" | "RESOLVED";
  sla_label: string;
  sla_due_at: string | null;
  escalation_count: number;
  latest_message: InboxMessageItem;
  messages: InboxMessageItem[];
  case_summary: CommsThreadCaseSummary;
}

export interface CommsSettings {
  sandbox_recipient_email: string;
  smtp_host: string;
  smtp_port: number;
  smtp_user: string;
  smtp_from: string;
  smtp_pass_set: boolean;
  imap_host: string;
  imap_port: number;
  imap_user: string;
  imap_pass_set: boolean;
  imap_poll_interval_sec: number;
  slack_webhook_url: string;
  auto_send_dispute_threshold_dec: string;
  app_public_url: string;
  smtp_configured: boolean;
  imap_configured: boolean;
  slack_configured: boolean;
  sandbox_active: boolean;
}

export interface HarvestedDocItem {
  document_id: number;
  filename?: string;
  doc_type?: string;
  doc_number?: string;
  po_number?: string | null;
  vendor_name?: string;
  ingestion_channel?: string;
  duplicate?: boolean;
  case_id?: number | null;
  case_number?: string | null;
  case_status?: string | null;
  intent?: string | null;
}

export interface HarvestedEmailItem {
  id: number;
  message_id: string;
  imap_uid: string | null;
  sender: string;
  subject: string;
  received_at: string;
  route_type: "CASE_REPLY" | "DOCUMENT_HARVEST" | "IGNORED_NO_ATTACHMENTS" | string;
  attachment_count: number;
  linked_case_numbers: string[];
  harvested_docs: HarvestedDocItem[];
  processing_status: "PROCESSED" | "ERROR" | string;
  error_message: string | null;
  created_at: string;
}

export interface BoardroomBriefMetrics {
  total_documents_ingested: number;
  documents_by_type: Record<string, number>;
  total_cases_processed: number;
  auto_approved_count: number;
  quarantined_count: number;
  investigating_count: number;
  disputed_count: number;
  rejected_count: number;
  touchless_rate_pct: number;
  total_billed_value_dec: string;
  total_net_payable_dec: string;
  overbilling_prevented_dec: string;
  fraud_prevented_dec: string;
  total_risk_exposure_dec: string;
  early_discounts_captured_dec: string;
  early_discounts_at_risk_dec: string;
  run_integrity_sha256: string;
  generated_at_utc: string;
}

export interface BoardroomBriefCitation {
  discrepancy_code: string;
  discrepancy_title: string;
  severity: string;
  financial_impact: string;
  line_or_clause_citation: string;
  metric_proof: string;
  policy_citation: string;
  audit_log_citation: string;
  document_sha256: string;
  deep_link_url: string;
  visual_crop_data_url?: string | null;
}

export interface BoardroomBriefException {
  urgency_rank: number;
  case_id: number;
  case_number: string;
  status: string;
  vendor_name: string;
  vendor_tier: string;
  invoice_number: string;
  po_number: string;
  grn_numbers: string[];
  billed_total: string;
  net_payable: string;
  financial_impact: string;
  severity: string;
  urgency_score: string;
  deadline_bonus_applied: boolean;
  title: string;
  explanation: string;
  recommended_action: string;
  citations: BoardroomBriefCitation;
}

export interface BoardroomBriefCaseRow {
  urgency_rank: string;
  case_id: number;
  case_number: string;
  status: string;
  vendor_name: string;
  vendor_tier: string;
  invoice_number: string;
  po_number: string;
  grn_numbers: string;
  billed_total: string;
  net_payable: string;
  quantified_risk_impact: string;
  discrepancy_type: string;
  severity: string;
  line_or_clause_citation: string;
  metric_proof: string;
  policy_citation: string;
  audit_log_citation: string;
  document_sha256: string;
  deep_link: string;
}

export interface BoardroomBriefPayload {
  metrics: BoardroomBriefMetrics;
  top_3_urgent_exceptions: BoardroomBriefException[];
  case_rows: BoardroomBriefCaseRow[];
  markdown: string;
}

export interface WarehouseMagicLine {
  line_id: number;
  sku: string | null;
  description: string;
  ordered_qty: string;
  uom: string;
  unit_price: string;
}

export interface WarehouseMagicContext {
  token: string;
  case_id: number;
  case_number: string;
  case_status: string;
  po_number: string;
  invoice_number: string;
  vendor_name: string;
  already_used: boolean;
  expires_at: string;
  submitted_payload?: Record<string, unknown> | null;
  lines: WarehouseMagicLine[];
}

export interface DiscountQueueItem {
  case_id: number;
  case_number: string;
  invoice_number: string;
  vendor_name: string;
  payment_terms: string | null;
  net_payable: string;
  discount_amount: string;
  net_if_paid_early: string;
  discount_deadline: string | null;
  days_remaining: number | null;
  annualized_yield_pct: string;
}

export interface VendorRiskItem {
  id: number;
  vendor_code: string;
  name: string;
  tax_id: string;
  tier: string;
  bank_account_number: string;
  bank_routing_code: string;
  historical_invoice_count: number;
  historical_discrepancy_count: number;
  discrepancy_rate_pct: number;
  risk_score: string;
  risk_tier: "HIGH" | "MEDIUM" | "LOW";
}

export interface GlEntryItem {
  id: number;
  case_id: number;
  journal_number: string;
  debit_account: string;
  credit_account: string;
  amount: string;
  discount_captured: string;
  payment_schedule_date: string | null;
  posted_at: string;
}

export interface AiModeConfig {
  demo_mock_ai: boolean;
  has_gemini_api_key: boolean;
  gemini_model: string;
  mode_label: string;
}

export interface UploadedDocResult {
  filename: string;
  document_id: number;
  doc_type: string;
  doc_number: string;
  po_number: string | null;
  vendor_name: string;
  line_items_count: number;
  avg_confidence: string;
  sha256_hash: string;
  duplicate: boolean;
  message: string;
  cases: Array<{
    id: number;
    case_number: string;
    status: string;
  }>;
}

export interface DocumentListItem {
  id: number;
  doc_type: string;
  doc_number: string;
  po_number_ref: string | null;
  vendor_name_raw: string;
  grand_total: string;
  issue_date: string | null;
}
