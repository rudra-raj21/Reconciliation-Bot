"use client";

import React, { createContext, useContext, useEffect, useRef, useState } from "react";
import { api } from "./api";
import type { AiModeConfig, AuditEventItem, RoiMetrics } from "./types";

export const SSE_API_BASE = (
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
).replace(/\/$/, "");

export interface StreamEnvelope {
  event_type: string;
  [key: string]: unknown;
}

interface LiveStreamContextValue {
  connected: boolean;
  roi: RoiMetrics | null;
  aiMode: AiModeConfig | null;
  events: AuditEventItem[];
  lastUpdateTick: number;
  refreshRoi: () => Promise<void>;
  toggleAiMode: (demoMockAi: boolean) => Promise<void>;
  subscribe: (fn: (ev: StreamEnvelope) => void) => () => void;
}

const LiveStreamContext = createContext<LiveStreamContextValue>({
  connected: false,
  roi: null,
  aiMode: null,
  events: [],
  lastUpdateTick: 0,
  refreshRoi: async () => {},
  toggleAiMode: async () => {},
  subscribe: () => () => {},
});

export function LiveStreamProvider({ children }: { children: React.ReactNode }) {
  const [connected, setConnected] = useState(false);
  const [roi, setRoi] = useState<RoiMetrics | null>(null);
  const [aiMode, setAiMode] = useState<AiModeConfig | null>(null);
  const [events, setEvents] = useState<AuditEventItem[]>([]);
  const [lastUpdateTick, setLastUpdateTick] = useState(0);
  const listenersRef = useRef<Set<(ev: StreamEnvelope) => void>>(new Set());

  const refreshRoi = async () => {
    try {
      const next = await api.getRoi();
      setRoi(next);
    } catch {
      // Backend might be booting
    }
  };

  const toggleAiMode = async (demoMockAi: boolean) => {
    const next = await api.setAiMode(demoMockAi);
    setAiMode(next);
  };

  useEffect(() => {
    void refreshRoi();
    api
      .getAiMode()
      .then((m) => setAiMode(m))
      .catch(() => {});
    api
      .listAuditEvents(80)
      .then((res) => setEvents(res.events))
      .catch(() => {});

    const es = new EventSource(`${SSE_API_BASE}/api/v1/events/stream`);

    es.addEventListener("connected", () => {
      setConnected(true);
    });

    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);

    es.onmessage = (msg) => {
      try {
        const parsed = JSON.parse(msg.data) as StreamEnvelope;
        if (parsed.event_type === "roi_updated") {
          setRoi(parsed as unknown as RoiMetrics);
        } else if (
          parsed.event_type === "trace_event" ||
          parsed.event_type === "case_updated"
        ) {
          const item = parsed as unknown as AuditEventItem;
          setEvents((prev) => [...prev.slice(-119), item]);
          setLastUpdateTick((t) => t + 1);
          void refreshRoi();
        } else if (parsed.event_type === "inbox_message") {
          setLastUpdateTick((t) => t + 1);
        }

        listenersRef.current.forEach((fn) => fn(parsed));
      } catch {
        // ignore keepalive / non-JSON
      }
    };

    return () => {
      es.close();
    };
  }, []);

  const subscribe = (fn: (ev: StreamEnvelope) => void) => {
    listenersRef.current.add(fn);
    return () => {
      listenersRef.current.delete(fn);
    };
  };

  return React.createElement(
    LiveStreamContext.Provider,
    {
      value: {
        connected,
        roi,
        aiMode,
        events,
        lastUpdateTick,
        refreshRoi,
        toggleAiMode,
        subscribe,
      },
    },
    children
  );
}

export function useLiveStream() {
  return useContext(LiveStreamContext);
}
