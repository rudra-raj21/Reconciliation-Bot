"use client";

import { useCallback, useEffect, useState } from "react";
import { InboxResolutionCenter } from "@/components/comms/InboxResolutionCenter";
import { api } from "@/lib/api";
import { useLiveStream } from "@/lib/sse";
import type { CommsSettings, CommsThreadItem, HarvestedEmailItem } from "@/lib/types";

export default function InboxPage() {
  const [threads, setThreads] = useState<CommsThreadItem[]>([]);
  const [harvestedEmails, setHarvestedEmails] = useState<HarvestedEmailItem[]>([]);
  const [settings, setSettings] = useState<CommsSettings | null>(null);
  const { lastUpdateTick } = useLiveStream();

  const load = useCallback(async () => {
    try {
      const [tRes, hRes, sRes] = await Promise.all([
        api.listCommsThreads(),
        api.listHarvestedEmails(),
        api.getCommsSettings(),
      ]);
      setThreads(tRes.threads);
      setHarvestedEmails(hRes.harvested_emails);
      setSettings(sRes);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, lastUpdateTick]);

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-lg font-semibold tracking-tight text-slate-900">
          Omnichannel AP Resolution Center
        </h1>
        <p className="mt-0.5 text-xs text-slate-500">
          Two-way Email (SMTP/IMAP + Autonomous Document Harvesting), Slack Warehouse Magic-Link Dispatch, Tiered Approval Guardrails, SLA Escalations, and Automated Intent Detection.
        </p>
      </div>
      <InboxResolutionCenter
        threads={threads}
        harvestedEmails={harvestedEmails}
        settings={settings}
        onRefresh={() => void load()}
      />
    </div>
  );
}
