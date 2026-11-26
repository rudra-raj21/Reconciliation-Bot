"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Clock,
  ExternalLink,
  FileText,
  Hash,
  Inbox,
  Mail,
  Paperclip,
  RefreshCw,
  Send,
  Settings2,
  ShieldAlert,
  Sparkles,
  Timer,
  X,
} from "lucide-react";
import { statusBadge } from "@/components/cases/CasesTable";
import { API_BASE, api } from "@/lib/api";
import type {
  CommsSettings,
  CommsThreadItem,
  HarvestedEmailItem,
  InboxMessageItem,
} from "@/lib/types";

type QueueFilter = "ALL" | "DRAFTS" | "AWAITING" | "WAREHOUSE" | "RESOLVED";

const FILTER_TABS: Array<{ id: QueueFilter; label: string }> = [
  { id: "ALL", label: "All" },
  { id: "DRAFTS", label: "Drafts to Approve" },
  { id: "AWAITING", label: "Awaiting Reply" },
  { id: "WAREHOUSE", label: "Warehouse" },
  { id: "RESOLVED", label: "Resolved" },
];

const INTENT_BADGE_META: Record<string, { label: string; cls: string }> = {
  CREDIT_NOTE_PROMISED: {
    label: "Credit Note Promised",
    cls: "border-emerald-200 bg-emerald-50 text-emerald-700",
  },
  PARTIAL_SHIPMENT_CONFIRMED: {
    label: "Partial Shipment Confirmed",
    cls: "border-sky-200 bg-sky-50 text-sky-700",
  },
  DISPUTE_REJECTED: {
    label: "Dispute Rejected",
    cls: "border-rose-200 bg-rose-50 text-rose-700",
  },
  BANK_CHANGE_EXPLANATION: {
    label: "Bank Change Explanation",
    cls: "border-amber-200 bg-amber-50 text-amber-800",
  },
  GENERAL_REPLY: {
    label: "General Reply",
    cls: "border-slate-200 bg-slate-100 text-slate-700",
  },
};

function deliveryBadge(mode?: string) {
  switch (mode) {
    case "LIVE_SMTP":
      return { label: "SMTP Live", cls: "border-emerald-200 bg-emerald-50 text-emerald-700" };
    case "LIVE_SLACK":
      return { label: "Slack Live", cls: "border-indigo-200 bg-indigo-50 text-indigo-700" };
    case "SANDBOX_REDIRECT":
      return { label: "Sandbox Redirect", cls: "border-amber-200 bg-amber-50 text-amber-800" };
    default:
      return { label: "Simulated", cls: "border-slate-200 bg-slate-100 text-slate-600" };
  }
}

function slaChipClass(status: CommsThreadItem["sla_status"]) {
  switch (status) {
    case "DRAFT_APPROVAL_NEEDED":
      return "border-amber-200 bg-amber-50 text-amber-800";
    case "OVERDUE":
      return "border-rose-200 bg-rose-50 text-rose-700";
    case "RESOLVED":
      return "border-emerald-200 bg-emerald-50 text-emerald-700";
    default:
      return "border-sky-200 bg-sky-50 text-sky-700";
  }
}

export function InboxResolutionCenter({
  threads,
  harvestedEmails,
  settings,
  onRefresh,
}: {
  threads: CommsThreadItem[];
  harvestedEmails: HarvestedEmailItem[];
  settings: CommsSettings | null;
  onRefresh: () => void;
}) {
  const [viewTab, setViewTab] = useState<"WORKSPACE" | "INTAKE_FEED">("WORKSPACE");
  const [filter, setFilter] = useState<QueueFilter>("ALL");
  const [selectedCaseId, setSelectedCaseId] = useState<number | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Draft inline editing state
  const [draftSubject, setDraftSubject] = useState("");
  const [draftBody, setDraftBody] = useState("");

  // Bottom composer state
  const [composerBody, setComposerBody] = useState("");
  const [composerChannel, setComposerChannel] = useState<"EMAIL" | "SLACK">("EMAIL");
  const [composerFile, setComposerFile] = useState<File | null>(null);

  // Text-reply simulator popover
  const [showTextSim, setShowTextSim] = useState(false);
  const [simSenderType, setSimSenderType] = useState<"VENDOR" | "WAREHOUSE">("VENDOR");
  const [simReplyText, setSimReplyText] = useState(
    "We will issue a Credit Note for $1,512.00 by Friday to resolve the overbilled units."
  );

  // Sandbox & Mail Server settings modal
  const [showSettingsModal, setShowSettingsModal] = useState(false);
  const [sandboxEmail, setSandboxEmail] = useState("");
  const [smtpHost, setSmtpHost] = useState("smtp.gmail.com");
  const [smtpPort, setSmtpPort] = useState("587");
  const [smtpUser, setSmtpUser] = useState("");
  const [smtpPass, setSmtpPass] = useState("");
  const [imapHost, setImapHost] = useState("imap.gmail.com");
  const [imapPort, setImapPort] = useState("993");
  const [imapUser, setImapUser] = useState("");
  const [imapPass, setImapPass] = useState("");
  const [slackUrl, setSlackUrl] = useState("");
  const [thresholdDec, setThresholdDec] = useState("500.00");
  const [appPublicUrl, setAppPublicUrl] = useState("http://localhost:3000");

  useEffect(() => {
    if (settings) {
      setSandboxEmail(settings.sandbox_recipient_email || "");
      setSmtpHost(settings.smtp_host || "smtp.gmail.com");
      setSmtpPort(String(settings.smtp_port || 587));
      setSmtpUser(settings.smtp_user || "");
      setSmtpPass("");
      setImapHost(settings.imap_host || "imap.gmail.com");
      setImapPort(String(settings.imap_port || 993));
      setImapUser(settings.imap_user || "");
      setImapPass("");
      setSlackUrl(settings.slack_webhook_url || "");
      setThresholdDec(settings.auto_send_dispute_threshold_dec || "500.00");
      setAppPublicUrl(settings.app_public_url || "http://localhost:3000");
    }
  }, [settings]);

  const filteredThreads = threads.filter((t) => {
    if (filter === "DRAFTS") return t.has_pending_draft;
    if (filter === "AWAITING") return t.awaiting_reply;
    if (filter === "WAREHOUSE") return t.is_warehouse;
    if (filter === "RESOLVED") return t.is_resolved;
    return true;
  });

  const activeThread =
    filteredThreads.find((t) => t.case_id === selectedCaseId) ||
    threads.find((t) => t.case_id === selectedCaseId) ||
    filteredThreads[0] ||
    threads[0] ||
    null;

  const pendingDraft: InboxMessageItem | undefined = activeThread?.messages.find(
    (m) => m.direction === "OUTBOUND" && m.approval_status === "PENDING_APPROVAL"
  );

  useEffect(() => {
    if (pendingDraft) {
      setDraftSubject(pendingDraft.subject);
      setDraftBody(pendingDraft.body);
    } else {
      setDraftSubject("");
      setDraftBody("");
    }
  }, [pendingDraft?.id, activeThread?.case_id]);

  const handleRunSlaCheck = async () => {
    setBusyAction("sla");
    setError(null);
    setBanner(null);
    try {
      const res = await api.runSlaCheck();
      setBanner(
        res.escalated_count > 0
          ? `SLA Check completed: checked ${res.checked_count} outbound thread(s), dispatched ${res.escalated_count} escalation reminder(s).`
          : `SLA Check completed: ${res.checked_count} active outbound message(s) inspected; none overdue.`
      );
      onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "SLA check failed");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSyncInbox = async () => {
    setBusyAction("sync-inbox");
    setError(null);
    setBanner(null);
    try {
      const res = await api.syncInbox();
      if (!res.ok) {
        setError(res.error || "Inbox sync failed");
      } else {
        setBanner(
          `Inbox synced cleanly: ${res.case_replies} case reply(ies), ${res.harvested_emails} document email(s) harvested (${res.harvested_documents} PDF/image doc(s) reconciled).`
        );
        onRefresh();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Inbox sync failed");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSendTestEmail = async () => {
    setBusyAction("test-email");
    setError(null);
    setBanner(null);
    try {
      const res = await api.sendTestEmail(sandboxEmail.trim() || undefined);
      if (!res.ok) {
        setError(res.error || "Test email failed");
      } else {
        setBanner(res.message || "Test email sent successfully.");
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Test email failed");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSimulateMultiEmail = async () => {
    setBusyAction("sim-multi-email");
    setError(null);
    setBanner(null);
    try {
      const res = await api.simulateMultiEmailBatch();
      const caseSummary = res.cases
        .map((c) => `${c.case_number} (${c.status})`)
        .join(", ");
      setBanner(
        `Harvested ${res.harvested_email_count} separate emails (PO + GRN + Invoice sorted & linked) -> ${caseSummary}.`
      );
      setViewTab("INTAKE_FEED");
      onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Multi-email batch simulation failed");
    } finally {
      setBusyAction(null);
    }
  };

  const handleApproveDraft = async () => {
    if (!activeThread || !pendingDraft) return;
    setBusyAction("approve-draft");
    setError(null);
    setBanner(null);
    try {
      const res = await api.sendCaseMessage(activeThread.case_id, {
        message_id: pendingDraft.id,
        subject: draftSubject,
        body: draftBody,
      });
      if (res.delivery_error) {
        setError(res.delivery_error);
      } else {
        setBanner(
          `Approved & dispatched outbound message (${res.message.delivery_mode}) to ${res.message.recipient_address}.`
        );
      }
      onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to approve and send draft");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSendComposer = async () => {
    if (!activeThread || !composerBody.trim()) return;
    setBusyAction("send-composer");
    setError(null);
    setBanner(null);
    try {
      const res = await api.sendCaseMessage(activeThread.case_id, {
        body: composerBody.trim(),
        channel: composerChannel,
        recipient_type: composerChannel === "SLACK" ? "WAREHOUSE" : "VENDOR",
        file: composerFile,
      });
      setComposerBody("");
      setComposerFile(null);
      if (res.delivery_error) {
        setError(res.delivery_error);
      } else {
        setBanner(
          `Sent ${res.message.channel} message (${res.message.delivery_mode}) to ${res.message.recipient_address}.`
        );
      }
      onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to send message");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSimulateCreditNote = async () => {
    if (!activeThread) return;
    setBusyAction("sim-cn");
    setError(null);
    setBanner(null);
    try {
      const res = await api.simulateVendorReply(activeThread.case_id);
      setBanner(
        `Vendor replied with ${res.credit_note_number} (-$${Number(
          res.credit_amount
        ).toLocaleString()}). Case ${res.case_number} transitioned to ${res.status} (Net Payable: $${Number(
          res.net_payable_amount
        ).toLocaleString()}).`
      );
      onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Credit Note simulation failed");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSimulateTextReply = async () => {
    if (!activeThread || !simReplyText.trim()) return;
    setBusyAction("sim-text");
    setError(null);
    setBanner(null);
    try {
      const res = await api.simulateInboundReply(activeThread.case_id, {
        sender_type: simSenderType,
        body: simReplyText.trim(),
      });
      setShowTextSim(false);
      setBanner(
        `Inbound ${simSenderType} reply processed -> Intent: ${res.detected_intent} (${(
          Number(res.intent_confidence) * 100
        ).toFixed(0)}%). ${res.intent_summary}`
      );
      onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Inbound text simulation failed");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveSettings = async () => {
    setBusyAction("save-settings");
    setError(null);
    setBanner(null);
    try {
      await api.updateCommsSettings({
        sandbox_recipient_email: sandboxEmail,
        smtp_host: smtpHost,
        smtp_port: Number(smtpPort) || 587,
        smtp_user: smtpUser,
        smtp_pass: smtpPass.trim() ? smtpPass : undefined,
        smtp_from: smtpUser || undefined,
        imap_host: imapHost,
        imap_port: Number(imapPort) || 993,
        imap_user: imapUser,
        imap_pass: imapPass.trim() ? imapPass : undefined,
        slack_webhook_url: slackUrl,
        auto_send_dispute_threshold_dec: thresholdDec,
        app_public_url: appPublicUrl,
      });
      setShowSettingsModal(false);
      setSmtpPass("");
      setImapPass("");
      setBanner("Saved Judge Sandbox & SMTP/IMAP Server configuration.");
      onRefresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to update settings");
    } finally {
      setBusyAction(null);
    }
  };

  const hasFraudHold = Boolean(
    activeThread?.case_summary.discrepancies.some(
      (d) =>
        d.code === "BEC_BANK_MISMATCH" || d.code === "NEAR_DUPLICATE_INVOICE"
    )
  );
  const hasResolvableVariance = Boolean(
    activeThread &&
      (Number(activeThread.overbill_prevented_amount) > 0 ||
        Number(activeThread.variance_amount) > 0 ||
        activeThread.case_summary.discrepancies.some((d) =>
          [
            "QTY_OVERBILL",
            "DAMAGED_GOODS_BILLED",
            "UNPLANNED_SURCHARGE",
            "PRICE_VARIANCE",
            "MATH_ERROR",
            "POLICY_VIOLATION",
            "VENDOR_DISPUTED_CLAIM",
          ].includes(d.code)
        ))
  );
  const canSimulateCreditNote = Boolean(
    activeThread &&
      (activeThread.case_status === "DISPUTED" ||
        activeThread.case_status === "QUARANTINED") &&
      !hasFraudHold &&
      hasResolvableVariance
  );

  return (
    <div className="space-y-4">
      {/* Top Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200/80 bg-white px-4 py-3 shadow-xs">
        <div className="flex flex-wrap items-center gap-2">
          {/* Email Transport Status Pill */}
          {settings?.sandbox_active ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-200 bg-amber-50 px-3 py-1 text-[11px] font-semibold text-amber-800">
              <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
              Sandbox → {settings.sandbox_recipient_email}
            </span>
          ) : settings?.smtp_configured ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-[11px] font-semibold text-emerald-700">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
              SMTP Live
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-[11px] font-medium text-slate-600">
              <span className="h-1.5 w-1.5 rounded-full bg-slate-400" />
              SMTP: Local Mode
            </span>
          )}

          {/* IMAP Poller Status Pill */}
          {settings?.imap_configured ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-[11px] font-semibold text-emerald-700">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
              IMAP Listener Live
            </span>
          ) : (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-[11px] font-medium text-slate-600">
              <span className="h-1.5 w-1.5 rounded-full bg-slate-400" />
              IMAP: Off
            </span>
          )}

          {/* Slack Transport Status Pill */}
          {settings?.slack_configured ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-indigo-200 bg-indigo-50 px-3 py-1 text-[11px] font-semibold text-indigo-700">
              <span className="h-1.5 w-1.5 rounded-full bg-indigo-500" />
              Slack Connected
            </span>
          ) : (
            <span className="hidden rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-[11px] font-medium text-slate-500 sm:inline-flex">
              Auto-Send ≤ ${Number(settings?.auto_send_dispute_threshold_dec || 500).toLocaleString()}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Workspace vs Email Intake Feed Switcher */}
          <div className="inline-flex items-center rounded-lg border border-slate-200/80 bg-slate-100/80 p-0.5">
            <button
              onClick={() => setViewTab("WORKSPACE")}
              className={`rounded-md px-2.5 py-1 text-xs font-medium transition-all ${
                viewTab === "WORKSPACE"
                  ? "bg-white text-slate-900 shadow-2xs font-semibold"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Threads ({threads.length})
            </button>
            <button
              onClick={() => setViewTab("INTAKE_FEED")}
              className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium transition-all ${
                viewTab === "INTAKE_FEED"
                  ? "bg-white text-slate-900 shadow-2xs font-semibold"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Inbox className="h-3 w-3" />
              Email Intake Feed ({harvestedEmails.length})
            </button>
          </div>

          <button
            onClick={() => void handleSyncInbox()}
            disabled={busyAction !== null}
            className="inline-flex items-center gap-1.5 rounded-lg border border-blue-200/80 bg-blue-50/70 px-3 py-1.5 text-xs font-semibold text-blue-700 transition-all duration-200 hover:bg-blue-100/70 active:scale-[0.99] disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${busyAction === "sync-inbox" ? "animate-spin" : ""}`} />
            {busyAction === "sync-inbox" ? "Syncing..." : "Sync Inbox Now"}
          </button>

          <button
            onClick={() => void handleSendTestEmail()}
            disabled={busyAction !== null}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200/80 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 shadow-2xs transition-all duration-200 hover:border-slate-300 hover:bg-slate-50 active:scale-[0.99] disabled:opacity-50"
          >
            <Send className="h-3.5 w-3.5 text-slate-500" />
            {busyAction === "test-email" ? "Sending..." : "Send Test Email"}
          </button>

          <button
            onClick={() => void handleRunSlaCheck()}
            disabled={busyAction !== null}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200/80 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 shadow-2xs transition-all duration-200 hover:border-slate-300 hover:bg-slate-50 active:scale-[0.99] disabled:opacity-50"
          >
            <Timer className="h-3.5 w-3.5 text-slate-500" />
            {busyAction === "sla" ? "Checking SLA..." : "Run SLA Check"}
          </button>

          <button
            onClick={() => setShowSettingsModal(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white shadow-xs transition-all duration-200 hover:bg-slate-800 active:scale-[0.99]"
          >
            <Settings2 className="h-3.5 w-3.5" />
            Sandbox &amp; Channel Settings
          </button>
        </div>
      </div>

      {banner && (
        <div className="flex items-center justify-between gap-2 rounded-xl border border-emerald-200/80 bg-emerald-50/80 px-4 py-3 text-xs font-medium text-emerald-800 shadow-xs">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
            <span>{banner}</span>
          </div>
          <button onClick={() => setBanner(null)} className="text-emerald-700 hover:text-emerald-900">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}
      {error && (
        <div className="flex items-center justify-between gap-2 rounded-xl border border-rose-200/80 bg-rose-50/80 px-4 py-3 text-xs font-medium text-rose-700 shadow-xs">
          <span>{error}</span>
          <button onClick={() => setError(null)} className="text-rose-700 hover:text-rose-900">
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* VIEW A: AUTONOMOUS EMAIL INTAKE FEED */}
      {viewTab === "INTAKE_FEED" ? (
        <div className="overflow-hidden rounded-xl border border-slate-200/80 bg-white shadow-xs">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-4">
            <div>
              <h2 className="text-sm font-semibold tracking-tight text-slate-900">
                Autonomous Email Intake &amp; Multi-Email Harvester Feed ({harvestedEmails.length})
              </h2>
              <p className="mt-0.5 text-xs text-slate-500">
                Incoming emails are scanned with <code>SINCE</code> + idempotent <code>ProcessedEmail</code> deduplication, extracted across separate emails, sorted <strong>PO → GRN → Invoice → Credit Note</strong>, and reconciled automatically.
              </p>
            </div>
            <button
              onClick={() => void handleSimulateMultiEmail()}
              disabled={busyAction !== null}
              className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-b from-blue-500 to-blue-600 px-3.5 py-2 text-xs font-semibold text-white shadow-xs transition-all hover:from-blue-600 hover:to-blue-700 active:scale-[0.99] disabled:opacity-50"
            >
              <Sparkles className="h-3.5 w-3.5" />
              {busyAction === "sim-multi-email"
                ? "Harvesting 3 Emails..."
                : "Ingest 3 Separate Emails (PO + GRN + Invoice)"}
            </button>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-200/80 bg-slate-50/90 text-[11px] font-medium uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="px-4 py-3">Sender &amp; Subject</th>
                  <th className="px-4 py-3">Route</th>
                  <th className="px-4 py-3">Extracted Documents &amp; Channel</th>
                  <th className="px-4 py-3">Linked Case</th>
                  <th className="px-4 py-3 text-right">Status / Timestamp</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {harvestedEmails.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="px-4 py-10 text-center text-slate-400">
                      No harvested emails logged yet. Configure IMAP in Settings + click <strong>Sync Inbox Now</strong>, or click <strong>Ingest 3 Separate Emails</strong> above.
                    </td>
                  </tr>
                ) : (
                  harvestedEmails.map((em) => (
                    <tr key={em.id} className="hover:bg-slate-50/80 transition-colors">
                      <td className="px-4 py-3">
                        <div className="font-semibold text-slate-900">{em.subject}</div>
                        <div className="font-mono text-[11px] text-slate-500">{em.sender}</div>
                      </td>
                      <td className="px-4 py-3">
                        <span
                          className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                            em.route_type === "DOCUMENT_HARVEST"
                              ? "border-blue-200 bg-blue-50 text-blue-700"
                              : em.route_type === "CASE_REPLY"
                                ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                                : "border-slate-200 bg-slate-100 text-slate-600"
                          }`}
                        >
                          {em.route_type}
                        </span>
                      </td>
                      <td className="px-4 py-3">
                        {em.harvested_docs.length === 0 ? (
                          <span className="text-slate-400">{em.attachment_count} attachment(s)</span>
                        ) : (
                          <div className="flex flex-wrap gap-1.5">
                            {em.harvested_docs.map((hd, idx) => (
                              <span
                                key={`${em.id}-doc-${idx}`}
                                className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2 py-0.5 font-mono text-[10px]"
                              >
                                <span className="rounded bg-slate-900 px-1 py-0.5 text-[9px] font-bold text-white">
                                  {hd.doc_type || "DOC"}
                                </span>
                                <span className="font-semibold text-slate-800">
                                  {hd.doc_number || hd.filename}
                                </span>
                                <span className="text-slate-400">
                                  ({hd.ingestion_channel || "EMAIL_AUTO"})
                                </span>
                              </span>
                            ))}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        {em.harvested_docs.some((d) => d.case_id) ? (
                          <div className="flex flex-wrap gap-1">
                            {em.harvested_docs
                              .filter((d) => d.case_id)
                              .map((d, idx) => (
                                <Link
                                  key={`${em.id}-case-${idx}`}
                                  href={`/cases/${d.case_id}`}
                                  className="inline-flex items-center gap-0.5 rounded-md border border-blue-200 bg-blue-50 px-2 py-0.5 font-mono text-[11px] font-semibold text-blue-700 hover:underline"
                                >
                                  {d.case_number} ({d.case_status})
                                  <ArrowUpRight className="h-3 w-3" />
                                </Link>
                              ))}
                          </div>
                        ) : em.linked_case_numbers.length > 0 ? (
                          <span className="font-mono text-xs text-slate-700">
                            {em.linked_case_numbers.join(", ")}
                          </span>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>
                      <td className="px-4 py-3 text-right tabular-nums">
                        <div
                          className={`text-[11px] font-semibold ${
                            em.processing_status === "ERROR" ? "text-rose-700" : "text-emerald-700"
                          }`}
                        >
                          {em.processing_status}
                        </div>
                        <div className="font-mono text-[10px] text-slate-400">
                          {new Date(em.received_at).toLocaleString()}
                        </div>
                        {em.error_message && (
                          <div className="text-[10px] text-rose-600">{em.error_message}</div>
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        /* VIEW B: 3-COLUMN CONTEXTUAL WORKSPACE */
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(260px,28fr)_minmax(0,44fr)_minmax(260px,28fr)]">
          {/* LEFT PANE (28%): Triage & SLA Queue */}
          <div className="flex flex-col overflow-hidden rounded-xl border border-slate-200/80 bg-white shadow-xs">
            <div className="border-b border-slate-100 p-3">
              <div className="mb-2 flex items-center justify-between">
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Triage &amp; SLA Queue ({filteredThreads.length})
                </h2>
              </div>
              <div className="flex flex-wrap gap-1 rounded-lg bg-slate-100/80 p-1">
                {FILTER_TABS.map((tab) => {
                  const active = filter === tab.id;
                  return (
                    <button
                      key={tab.id}
                      onClick={() => setFilter(tab.id)}
                      className={`rounded-md px-2 py-1 text-[11px] font-medium transition-all duration-150 ${
                        active
                          ? "bg-white text-slate-900 shadow-2xs font-semibold"
                          : "text-slate-600 hover:text-slate-900"
                      }`}
                    >
                      {tab.label}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="max-h-[700px] divide-y divide-slate-100 overflow-y-auto">
              {filteredThreads.length === 0 ? (
                <div className="p-8 text-center text-xs text-slate-400">
                  No matching threads yet. Run the 5-Scenario Demo Batch or upload an invoice with missing GRN/variance.
                </div>
              ) : (
                filteredThreads.map((t) => {
                  const selected = activeThread?.case_id === t.case_id;
                  const sBadge = statusBadge(t.case_status);
                  const varianceNum = Number(
                    Number(t.overbill_prevented_amount) > 0
                      ? t.overbill_prevented_amount
                      : t.variance_amount
                  );

                  return (
                    <button
                      key={t.case_id}
                      onClick={() => setSelectedCaseId(t.case_id)}
                      className={`w-full p-3.5 text-left transition-all duration-150 ${
                        selected
                          ? "bg-blue-50/50 border-l-2 border-l-blue-600"
                          : "hover:bg-slate-50/80"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            {t.primary_channel === "SLACK" ? (
                              <Hash className="h-3.5 w-3.5 shrink-0 text-indigo-600" />
                            ) : (
                              <Mail className="h-3.5 w-3.5 shrink-0 text-blue-600" />
                            )}
                            <span className="truncate text-xs font-semibold text-slate-900">
                              {t.vendor_name}
                            </span>
                          </div>
                          <div className="mt-0.5 font-mono text-[11px] text-slate-500 tabular-nums">
                            {t.case_number}
                          </div>
                        </div>
                        <span className="shrink-0 font-mono text-xs font-semibold text-slate-900 tabular-nums">
                          ${varianceNum.toLocaleString()}
                        </span>
                      </div>

                      <p className="mt-1.5 line-clamp-1 text-[11px] text-slate-600">
                        {t.latest_message.subject}
                      </p>

                      <div className="mt-2 flex flex-wrap items-center justify-between gap-1.5">
                        <span
                          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${sBadge.cls}`}
                        >
                          <span className={`h-1.5 w-1.5 rounded-full ${sBadge.dotCls}`} />
                          {t.case_status}
                        </span>
                        <span
                          className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold tabular-nums ${slaChipClass(
                            t.sla_status
                          )}`}
                        >
                          <Clock className="h-2.5 w-2.5" />
                          {t.sla_label}
                        </span>
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </div>

          {/* CENTER PANE (44%): Grounded Thread & Rich Composer */}
          <div className="flex flex-col overflow-hidden rounded-xl border border-slate-200/80 bg-white shadow-xs">
            {!activeThread ? (
              <div className="flex h-[560px] flex-col items-center justify-center p-8 text-center">
                <Mail className="h-8 w-8 text-slate-300" />
                <p className="mt-2 text-sm font-medium text-slate-600">
                  Select a conversation thread or run the 5-Scenario Demo Batch
                </p>
                <p className="mt-1 text-xs text-slate-400">
                  Live Email (SMTP/IMAP), Slack Warehouse pings, and automated Intent Detection appear here.
                </p>
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 bg-slate-50/60 px-4 py-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <h3 className="truncate text-sm font-semibold tracking-tight text-slate-900">
                        {activeThread.vendor_name}
                      </h3>
                      <span className="font-mono text-xs text-slate-500">
                        {activeThread.case_number}
                      </span>
                    </div>
                    <p className="mt-0.5 truncate font-mono text-[11px] text-slate-500">
                      {activeThread.latest_message.recipient_address}
                    </p>
                  </div>

                  {activeThread.case_summary.magic_link_url && (
                    <Link
                      href={activeThread.case_summary.magic_link_url.replace(/^https?:\/\/[^/]+/, "")}
                      className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-[11px] font-semibold text-indigo-700 hover:bg-indigo-100"
                    >
                      <ExternalLink className="h-3 w-3" />
                      Warehouse Mobile Portal
                    </Link>
                  )}
                </div>

                {/* Draft Approval Banner */}
                {pendingDraft && (
                  <div className="border-b border-amber-200/80 bg-amber-50/70 p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2 text-xs font-semibold text-amber-900">
                        <AlertTriangle className="h-4 w-4 text-amber-600" />
                        <span>
                          Tiered Approval Guardrail: Variance exceeds $
                          {Number(settings?.auto_send_dispute_threshold_dec || 500).toLocaleString()} threshold — Review Draft Before Sending
                        </span>
                      </div>
                    </div>
                    <div className="mt-2.5 space-y-2">
                      <input
                        type="text"
                        value={draftSubject}
                        onChange={(e) => setDraftSubject(e.target.value)}
                        className="w-full rounded-lg border border-amber-200 bg-white px-3 py-1.5 font-mono text-xs text-slate-900 focus:border-blue-500 focus:outline-none"
                      />
                      <textarea
                        rows={4}
                        value={draftBody}
                        onChange={(e) => setDraftBody(e.target.value)}
                        className="w-full rounded-lg border border-amber-200 bg-white p-2.5 text-xs leading-relaxed text-slate-800 focus:border-blue-500 focus:outline-none"
                      />
                      <div className="flex items-center justify-end gap-2">
                        <button
                          onClick={() => void handleApproveDraft()}
                          disabled={busyAction !== null}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-gradient-to-b from-blue-500 to-blue-600 px-3.5 py-2 text-xs font-semibold text-white shadow-xs transition-all duration-200 ease-out hover:from-blue-600 hover:to-blue-700 active:scale-[0.99] disabled:opacity-50"
                        >
                          <Send className="h-3.5 w-3.5" />
                          {busyAction === "approve-draft"
                            ? "Dispatching..."
                            : "Approve & Send Now"}
                        </button>
                      </div>
                    </div>
                  </div>
                )}

                {/* Chronological Messages */}
                <div className="max-h-[440px] flex-1 space-y-3.5 overflow-y-auto p-4">
                  {activeThread.messages.map((m) => {
                    const isInbound = m.direction === "INBOUND";
                    const dBadge = deliveryBadge(m.delivery_mode);
                    const intentMeta = m.detected_intent
                      ? INTENT_BADGE_META[m.detected_intent] || INTENT_BADGE_META.GENERAL_REPLY
                      : null;

                    return (
                      <div
                        key={m.id}
                        className={`rounded-xl border border-slate-200/80 border-l-4 p-4 shadow-2xs ${
                          isInbound
                            ? "border-l-emerald-500 bg-emerald-50/15"
                            : m.status === "FAILED"
                              ? "border-l-rose-500 bg-rose-50/20"
                              : m.approval_status === "PENDING_APPROVAL"
                                ? "border-l-amber-500 bg-amber-50/20"
                                : "border-l-blue-500 bg-white"
                        }`}
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span
                              className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                                isInbound
                                  ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                                  : "border-blue-200 bg-blue-50 text-blue-700"
                              }`}
                            >
                              {m.direction} • {m.recipient_type}
                            </span>
                            <span
                              className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${dBadge.cls}`}
                            >
                              {dBadge.label}
                            </span>
                            {m.status === "FAILED" && (
                              <span className="rounded-full border border-rose-200 bg-rose-100 px-2 py-0.5 text-[10px] font-semibold text-rose-700">
                                SMTP FAILED
                              </span>
                            )}
                            {m.approval_status === "PENDING_APPROVAL" && (
                              <span className="rounded-full border border-amber-200 bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-800">
                                PENDING_APPROVAL
                              </span>
                            )}
                            {intentMeta && (
                              <span
                                className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-semibold ${intentMeta.cls}`}
                              >
                                <Sparkles className="h-2.5 w-2.5" />
                                Intent: {intentMeta.label}
                                {m.intent_confidence &&
                                  ` · ${(Number(m.intent_confidence) * 100).toFixed(0)}%`}
                              </span>
                            )}
                          </div>
                          <span className="font-mono text-[10px] text-slate-400 tabular-nums">
                            {new Date(m.created_at).toLocaleString()}
                          </span>
                        </div>

                        <div className="mt-2 text-xs font-semibold text-slate-900">
                          {m.subject}
                        </div>

                        {m.evidence_rows && m.evidence_rows.length > 0 && (
                          <div className="mt-2.5 overflow-hidden rounded-lg border border-slate-200/80 bg-slate-50/70">
                            <div className="border-b border-slate-200/70 px-3 py-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                              Grounded Discrepancy Evidence
                            </div>
                            <div className="overflow-x-auto">
                              <table className="w-full text-left text-[11px] tabular-nums">
                                <thead className="border-b border-slate-200/70 bg-white/80 text-[10px] text-slate-500">
                                  <tr>
                                    <th className="px-2.5 py-1.5">SKU / Item</th>
                                    <th className="px-2.5 py-1.5 text-right">Ordered</th>
                                    <th className="px-2.5 py-1.5 text-right">Accepted</th>
                                    <th className="px-2.5 py-1.5 text-right">Billed</th>
                                    <th className="px-2.5 py-1.5 text-right">Variance</th>
                                  </tr>
                                </thead>
                                <tbody className="divide-y divide-slate-200/50">
                                  {m.evidence_rows.map((r, rIdx) => (
                                    <tr key={`${m.id}-ev-${rIdx}`}>
                                      <td className="px-2.5 py-1.5 font-mono text-slate-800">
                                        {r.sku}
                                      </td>
                                      <td className="px-2.5 py-1.5 text-right font-mono text-slate-600">
                                        {r.ordered}
                                      </td>
                                      <td className="px-2.5 py-1.5 text-right font-mono text-emerald-700">
                                        {r.accepted}
                                      </td>
                                      <td className="px-2.5 py-1.5 text-right font-mono text-slate-800">
                                        {r.billed}
                                      </td>
                                      <td className="px-2.5 py-1.5 text-right font-mono font-semibold text-rose-700">
                                        {r.variance}
                                      </td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          </div>
                        )}

                        {m.intent_summary && (
                          <p className="mt-2 rounded-md border border-slate-200/70 bg-slate-50 px-2.5 py-1.5 text-[11px] font-medium text-slate-700">
                            {m.intent_summary}
                          </p>
                        )}

                        <pre className="mt-2.5 whitespace-pre-wrap rounded-lg border border-slate-200/60 bg-slate-50/70 p-3 font-sans text-xs leading-relaxed text-slate-700">
                          {m.body}
                        </pre>

                        {m.attachment_document_id && (
                          <div className="mt-2.5 flex flex-wrap items-center gap-2">
                            <Link
                              href={`/cases/${m.case_id}`}
                              className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-[11px] font-semibold text-emerald-800 hover:bg-emerald-100"
                            >
                              <FileText className="h-3.5 w-3.5" />
                              Inspect {m.attachment_doc_type || "Document"}{" "}
                              {m.attachment_doc_number ? `(${m.attachment_doc_number})` : ""} in 3-Pane Viewer
                              <ArrowUpRight className="h-3 w-3" />
                            </Link>
                            <a
                              href={`${API_BASE}/api/v1/documents/${m.attachment_document_id}/file`}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-50"
                            >
                              View File PDF
                            </a>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>

                {/* Bottom Composer + Smart Chips + Demo Simulators */}
                <div className="border-t border-slate-200/80 bg-slate-50/60 p-4 space-y-3">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                      Smart Replies:
                    </span>
                    <button
                      type="button"
                      onClick={() =>
                        setComposerBody(
                          `Please issue a revised invoice or Credit Note for ${activeThread.case_summary.invoice_number || activeThread.case_number} reflecting accepted quantities so we can release payment immediately.`
                        )
                      }
                      className="rounded-full border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:border-blue-300 hover:text-blue-700"
                    >
                      Request Revised Invoice
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        setComposerBody(
                          `We have confirmed partial receipt for ${activeThread.case_summary.po_number || "this PO"}. Please credit the unreceived balance and close out the shipment.`
                        )
                      }
                      className="rounded-full border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:border-blue-300 hover:text-blue-700"
                    >
                      Accept Partial &amp; Close
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        setComposerBody(
                          `Escalating ${activeThread.case_number} (${activeThread.vendor_name}) to Procurement due to unresolved variance ($${Number(
                            activeThread.variance_amount
                          ).toLocaleString()}).`
                        )
                      }
                      className="rounded-full border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-700 hover:border-blue-300 hover:text-blue-700"
                    >
                      Escalate to Procurement
                    </button>
                  </div>

                  <div className="space-y-2 rounded-xl border border-slate-200 bg-white p-3">
                    <textarea
                      rows={2}
                      value={composerBody}
                      onChange={(e) => setComposerBody(e.target.value)}
                      placeholder="Write a message to the vendor or warehouse..."
                      className="w-full resize-none border-0 bg-transparent text-xs text-slate-800 placeholder:text-slate-400 focus:outline-none"
                    />
                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <select
                          value={composerChannel}
                          onChange={(e) => setComposerChannel(e.target.value as "EMAIL" | "SLACK")}
                          className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-medium text-slate-700"
                        >
                          <option value="EMAIL">Channel: Email</option>
                          <option value="SLACK">Channel: Slack</option>
                        </select>
                        <label className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100">
                          <Paperclip className="h-3 w-3" />
                          {composerFile ? composerFile.name : "Attach File"}
                          <input
                            type="file"
                            className="hidden"
                            onChange={(e) => setComposerFile(e.target.files?.[0] || null)}
                          />
                        </label>
                      </div>
                      <button
                        onClick={() => void handleSendComposer()}
                        disabled={!composerBody.trim() || busyAction !== null}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white transition-all duration-200 hover:bg-slate-800 active:scale-[0.99] disabled:opacity-50"
                      >
                        <Send className="h-3 w-3" />
                        Send Message
                      </button>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200/80 bg-white px-3 py-2">
                    <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                      Demo Simulators
                    </span>
                    <div className="flex flex-wrap items-center gap-2">
                      {hasFraudHold && (
                        <span className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1 text-[11px] font-semibold text-rose-700">
                          <ShieldAlert className="h-3 w-3" />
                          Fraud Hold Locked — Human Override Required
                        </span>
                      )}
                      {canSimulateCreditNote && (
                        <button
                          onClick={() => void handleSimulateCreditNote()}
                          disabled={busyAction !== null}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-[11px] font-semibold text-white shadow-2xs transition-all hover:bg-emerald-700 active:scale-[0.99] disabled:opacity-50"
                        >
                          <Send className="h-3 w-3" />
                          {busyAction === "sim-cn"
                            ? "Generating Credit Note PDF..."
                            : "Simulate Vendor Reply (Send Credit Note PDF)"}
                        </button>
                      )}
                      <button
                        onClick={() => setShowTextSim((v) => !v)}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-[11px] font-semibold text-slate-700 hover:bg-slate-100"
                      >
                        <Sparkles className="h-3 w-3 text-blue-600" />
                        Simulate Text Reply (Test Intent)
                      </button>
                    </div>
                  </div>

                  {showTextSim && (
                    <div className="space-y-2 rounded-xl border border-blue-200 bg-blue-50/50 p-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[11px] font-semibold text-blue-950">
                          Test Inbound Intent Classification
                        </span>
                        <select
                          value={simSenderType}
                          onChange={(e) =>
                            setSimSenderType(e.target.value as "VENDOR" | "WAREHOUSE")
                          }
                          className="rounded border border-blue-200 bg-white px-2 py-1 text-[11px]"
                        >
                          <option value="VENDOR">Sender: Vendor</option>
                          <option value="WAREHOUSE">Sender: Warehouse</option>
                        </select>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        <button
                          type="button"
                          onClick={() => {
                            setSimSenderType("VENDOR");
                            setSimReplyText(
                              "We apologize for the overbill and will issue a Credit Note for $1,512.00 by Friday."
                            );
                          }}
                          className="rounded-full border border-emerald-200 bg-white px-2 py-0.5 text-[10px] font-medium text-emerald-700"
                        >
                          Promise Credit Note
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setSimSenderType("VENDOR");
                            setSimReplyText(
                              "We disagree with this dispute. Charges are valid and stand as billed — we cannot issue credit."
                            );
                          }}
                          className="rounded-full border border-rose-200 bg-white px-2 py-0.5 text-[10px] font-medium text-rose-700"
                        >
                          Reject Dispute
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setSimSenderType("VENDOR");
                            setSimReplyText(
                              "Partial shipment confirmed; the remaining 10 backorder units have ETA 2026-12-02."
                            );
                          }}
                          className="rounded-full border border-sky-200 bg-white px-2 py-0.5 text-[10px] font-medium text-sky-700"
                        >
                          Backorder ETA
                        </button>
                      </div>
                      <textarea
                        rows={2}
                        value={simReplyText}
                        onChange={(e) => setSimReplyText(e.target.value)}
                        className="w-full rounded-lg border border-blue-200 bg-white p-2 text-xs text-slate-800 focus:outline-none"
                      />
                      <div className="flex justify-end gap-2">
                        <button
                          onClick={() => setShowTextSim(false)}
                          className="rounded-lg px-2.5 py-1 text-[11px] font-medium text-slate-600"
                        >
                          Cancel
                        </button>
                        <button
                          onClick={() => void handleSimulateTextReply()}
                          disabled={busyAction !== null}
                          className="rounded-lg bg-blue-600 px-3 py-1 text-[11px] font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
                        >
                          {busyAction === "sim-text"
                            ? "Classifying Intent..."
                            : "Simulate Inbound Text Reply"}
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              </>
            )}
          </div>

          {/* RIGHT PANE (28%): Live Case Financial Context Drawer */}
          <div className="flex flex-col gap-4">
            {!activeThread ? (
              <div className="rounded-xl border border-slate-200/80 bg-white p-6 text-center text-xs text-slate-400 shadow-xs">
                Case financial context appears here when a thread is selected.
              </div>
            ) : (
              <div className="rounded-xl border border-slate-200/80 bg-white p-4 shadow-xs space-y-4">
                <div className="flex items-center justify-between border-b border-slate-100 pb-3">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                    Live Financial Context
                  </h3>
                  <Link
                    href={`/cases/${activeThread.case_id}`}
                    className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-slate-800"
                  >
                    Open 3-Pane Visual Inspector
                    <ArrowUpRight className="h-3 w-3" />
                  </Link>
                </div>

                <div className="grid grid-cols-2 gap-2 text-xs">
                  <div className="rounded-lg border border-slate-200/80 bg-slate-50/70 p-2.5">
                    <div className="text-[10px] font-medium uppercase text-slate-400">PO #</div>
                    <div className="mt-0.5 truncate font-mono font-semibold text-slate-900">
                      {activeThread.case_summary.po_number || "Unlinked"}
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-200/80 bg-slate-50/70 p-2.5">
                    <div className="text-[10px] font-medium uppercase text-slate-400">Invoice #</div>
                    <div className="mt-0.5 truncate font-mono font-semibold text-slate-900">
                      {activeThread.case_summary.invoice_number || "N/A"}
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-200/80 bg-slate-50/70 p-2.5">
                    <div className="text-[10px] font-medium uppercase text-slate-400">GRN #</div>
                    <div className="mt-0.5 truncate font-mono font-semibold text-emerald-700">
                      {activeThread.case_summary.grn_numbers.length > 0
                        ? activeThread.case_summary.grn_numbers.join(", ")
                        : "Pending GRN"}
                    </div>
                  </div>
                  <div className="rounded-lg border border-slate-200/80 bg-slate-50/70 p-2.5">
                    <div className="text-[10px] font-medium uppercase text-slate-400">Credit Notes</div>
                    <div className="mt-0.5 truncate font-mono font-semibold text-slate-700">
                      {activeThread.case_summary.credit_note_numbers.length > 0
                        ? activeThread.case_summary.credit_note_numbers.join(", ")
                        : "None yet"}
                    </div>
                  </div>
                </div>

                <div className="space-y-2 rounded-xl border border-slate-200/80 bg-slate-50/50 p-3 text-xs tabular-nums">
                  <div className="flex items-center justify-between">
                    <span className="text-slate-500">Billed Total</span>
                    <span className="font-mono font-semibold text-slate-900">
                      ${Number(activeThread.case_summary.original_billed_total).toLocaleString()}
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-slate-500">Net Payable</span>
                    <span className="font-mono font-bold text-slate-900">
                      ${Number(activeThread.case_summary.net_payable_amount).toLocaleString()}
                    </span>
                  </div>
                  <div className="flex items-center justify-between">
                    <span className="text-slate-500">Overbill Prevented</span>
                    <span className="font-mono font-semibold text-emerald-700">
                      ${Number(activeThread.case_summary.overbill_prevented_amount).toLocaleString()}
                    </span>
                  </div>
                  <div className="flex items-center justify-between border-t border-slate-200/60 pt-2">
                    <span className="text-slate-500">Open Variance</span>
                    <span className="font-mono font-semibold text-rose-700">
                      ${Number(activeThread.case_summary.variance_amount).toLocaleString()}
                    </span>
                  </div>
                </div>

                {Number(activeThread.case_summary.discount_eligible_amount) > 0 && (
                  <div className="rounded-xl border border-emerald-200/80 bg-emerald-50/70 p-3 text-xs tabular-nums">
                    <div className="flex items-center justify-between font-semibold text-emerald-900">
                      <span>Early-Payment Discount</span>
                      <span className="font-mono">
                        ${Number(activeThread.case_summary.discount_eligible_amount).toLocaleString()}
                      </span>
                    </div>
                    <div className="mt-1 flex items-center justify-between text-[11px] text-emerald-700">
                      <span>
                        Deadline: {activeThread.case_summary.discount_deadline || "N/A"}
                        {activeThread.case_summary.discount_days_remaining !== null &&
                          ` (${activeThread.case_summary.discount_days_remaining}d left)`}
                      </span>
                      {activeThread.case_summary.annualized_yield_pct && (
                        <span className="font-mono font-bold">
                          {activeThread.case_summary.annualized_yield_pct}% APR
                        </span>
                      )}
                    </div>
                  </div>
                )}

                {Number(activeThread.case_summary.po_ledger.ordered_qty) > 0 && (
                  <div className="space-y-2 rounded-xl border border-slate-200/80 bg-white p-3">
                    <div className="flex items-center justify-between text-[11px] font-semibold text-slate-700 tabular-nums">
                      <span>N-to-M PO Quantity Ledger</span>
                      <span className="font-mono text-slate-500">
                        {Number(activeThread.case_summary.po_ledger.accepted_qty)} /{" "}
                        {Number(activeThread.case_summary.po_ledger.ordered_qty)} acc
                      </span>
                    </div>
                    {(() => {
                      const ord = Math.max(
                        1,
                        Number(activeThread.case_summary.po_ledger.ordered_qty)
                      );
                      const accPct = Math.min(
                        100,
                        Math.round(
                          (Number(activeThread.case_summary.po_ledger.accepted_qty) / ord) * 100
                        )
                      );
                      return (
                        <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100">
                          <div
                            className="h-full rounded-full bg-emerald-500 transition-all duration-300"
                            style={{ width: `${accPct}%` }}
                          />
                        </div>
                      );
                    })()}
                    <div className="grid grid-cols-3 gap-1 font-mono text-[10px] text-slate-500 tabular-nums">
                      <span>Ord: {Number(activeThread.case_summary.po_ledger.ordered_qty)}</span>
                      <span className="text-rose-600">
                        Rej: {Number(activeThread.case_summary.po_ledger.rejected_qty)}
                      </span>
                      <span className="text-right">
                        NetBill:{" "}
                        {Number(activeThread.case_summary.po_ledger.billed_qty) -
                          Number(activeThread.case_summary.po_ledger.credited_qty)}
                      </span>
                    </div>
                  </div>
                )}

                {activeThread.case_summary.discrepancies.length > 0 && (
                  <div className="space-y-1.5">
                    <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                      Active Holds &amp; Flags
                    </div>
                    {activeThread.case_summary.discrepancies.map((d, idx) => (
                      <div
                        key={`${d.code}-${idx}`}
                        className="flex items-start gap-2 rounded-lg border border-slate-200/80 bg-slate-50/70 p-2 text-[11px]"
                      >
                        <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" />
                        <div>
                          <div className="font-mono font-semibold text-slate-800">{d.code}</div>
                          <div className="text-slate-600">{d.title}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Sandbox & Email Server Settings Modal */}
      {showSettingsModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4 backdrop-blur-xs">
          <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div>
                <h3 className="text-sm font-semibold text-slate-900">
                  Judge Sandbox &amp; Email Server Settings (SMTP / IMAP / Slack)
                </h3>
                <p className="text-xs text-slate-500">
                  For Gmail, use <code className="font-mono">smtp.gmail.com</code> (port 587) &amp;{" "}
                  <code className="font-mono">imap.gmail.com</code> (port 993) with a 16-character Google App Password.
                </p>
              </div>
              <button
                onClick={() => setShowSettingsModal(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mt-4 space-y-4 text-xs">
              {/* Judge Sandbox Redirect */}
              <div className="rounded-xl border border-amber-200/80 bg-amber-50/40 p-3.5 space-y-1.5">
                <label className="block font-semibold text-amber-950">
                  Judge Sandbox Recipient Email (Optional Override)
                </label>
                <input
                  type="email"
                  value={sandboxEmail}
                  onChange={(e) => setSandboxEmail(e.target.value)}
                  placeholder="judge@company.com (leaves vendor untouched & sets Reply-To: monitored inbox)"
                  className="w-full rounded-lg border border-amber-200 bg-white px-3 py-2 text-xs focus:border-blue-500 focus:outline-none"
                />
              </div>

              {/* Outbound SMTP */}
              <div className="rounded-xl border border-slate-200/80 bg-slate-50/50 p-3.5 space-y-2.5">
                <div className="font-semibold text-slate-900">
                  Outbound Email Server (SMTP)
                </div>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                  <div className="sm:col-span-2">
                    <label className="mb-1 block text-[11px] font-medium text-slate-600">SMTP Host</label>
                    <input
                      type="text"
                      value={smtpHost}
                      onChange={(e) => setSmtpHost(e.target.value)}
                      className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-mono text-xs focus:border-blue-500 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] font-medium text-slate-600">SMTP Port</label>
                    <input
                      type="number"
                      value={smtpPort}
                      onChange={(e) => setSmtpPort(e.target.value)}
                      className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-mono text-xs focus:border-blue-500 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] font-medium text-slate-600">SMTP Email User</label>
                    <input
                      type="email"
                      value={smtpUser}
                      onChange={(e) => setSmtpUser(e.target.value)}
                      placeholder="your-bot@gmail.com"
                      className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs focus:border-blue-500 focus:outline-none"
                    />
                  </div>
                  <div className="sm:col-span-2">
                    <label className="mb-1 block text-[11px] font-medium text-slate-600">
                      SMTP App Password {settings?.smtp_pass_set && "(Saved • leave blank to keep)"}
                    </label>
                    <input
                      type="password"
                      value={smtpPass}
                      onChange={(e) => setSmtpPass(e.target.value)}
                      placeholder={settings?.smtp_pass_set ? "••••••••••••••••" : "16-char Google App Password"}
                      className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-mono text-xs focus:border-blue-500 focus:outline-none"
                    />
                  </div>
                </div>
              </div>

              {/* Inbound IMAP */}
              <div className="rounded-xl border border-slate-200/80 bg-slate-50/50 p-3.5 space-y-2.5">
                <div className="font-semibold text-slate-900">
                  Inbound Auto-Harvester &amp; Reply Listener (IMAP)
                </div>
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                  <div className="sm:col-span-2">
                    <label className="mb-1 block text-[11px] font-medium text-slate-600">IMAP Host</label>
                    <input
                      type="text"
                      value={imapHost}
                      onChange={(e) => setImapHost(e.target.value)}
                      className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-mono text-xs focus:border-blue-500 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] font-medium text-slate-600">IMAP Port</label>
                    <input
                      type="number"
                      value={imapPort}
                      onChange={(e) => setImapPort(e.target.value)}
                      className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-mono text-xs focus:border-blue-500 focus:outline-none"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-[11px] font-medium text-slate-600">IMAP Email User</label>
                    <input
                      type="email"
                      value={imapUser}
                      onChange={(e) => setImapUser(e.target.value)}
                      placeholder="same as SMTP or monitored inbox"
                      className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs focus:border-blue-500 focus:outline-none"
                    />
                  </div>
                  <div className="sm:col-span-2">
                    <label className="mb-1 block text-[11px] font-medium text-slate-600">
                      IMAP App Password {settings?.imap_pass_set && "(Saved • leave blank to keep)"}
                    </label>
                    <input
                      type="password"
                      value={imapPass}
                      onChange={(e) => setImapPass(e.target.value)}
                      placeholder={settings?.imap_pass_set ? "••••••••••••••••" : "16-char Google App Password"}
                      className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-mono text-xs focus:border-blue-500 focus:outline-none"
                    />
                  </div>
                </div>
              </div>

              {/* Slack + Threshold */}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div className="sm:col-span-3">
                  <label className="mb-1 block font-semibold text-slate-700">
                    Slack Incoming Webhook URL
                  </label>
                  <input
                    type="url"
                    value={slackUrl}
                    onChange={(e) => setSlackUrl(e.target.value)}
                    placeholder="https://hooks.slack.com/services/..."
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs focus:border-blue-500 focus:outline-none"
                  />
                </div>
                <div>
                  <label className="mb-1 block font-semibold text-slate-700">
                    Auto-Send Threshold ($)
                  </label>
                  <input
                    type="text"
                    value={thresholdDec}
                    onChange={(e) => setThresholdDec(e.target.value)}
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs focus:border-blue-500 focus:outline-none"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="mb-1 block font-semibold text-slate-700">
                    Public App URL (Magic Links)
                  </label>
                  <input
                    type="text"
                    value={appPublicUrl}
                    onChange={(e) => setAppPublicUrl(e.target.value)}
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs focus:border-blue-500 focus:outline-none"
                  />
                </div>
              </div>
            </div>

            <div className="mt-5 flex flex-wrap justify-between gap-2 border-t border-slate-100 pt-4">
              <button
                type="button"
                onClick={() => void handleSendTestEmail()}
                disabled={busyAction !== null}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                <Send className="h-3.5 w-3.5" />
                {busyAction === "test-email" ? "Sending Test..." : "Send Test Email"}
              </button>
              <div className="flex gap-2">
                <button
                  onClick={() => setShowSettingsModal(false)}
                  className="rounded-lg border border-slate-200 px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  Cancel
                </button>
                <button
                  onClick={() => void handleSaveSettings()}
                  disabled={busyAction !== null}
                  className="rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  {busyAction === "save-settings" ? "Saving..." : "Save Channel Settings"}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
