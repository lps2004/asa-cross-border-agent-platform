import { useEffect, useRef, useState } from "react";
import { consumeSse, loadIdentity, parseEventFrame } from "../api/client";
import type { RunEvent } from "../api/types";

export interface EventStreamState {
  events: RunEvent[];
  connected: boolean;
  reconnecting: boolean;
  /** True only after a terminal run event closed the stream normally. */
  ended: boolean;
  error: string | null;
  lastEventId: number | null;
}

const TERMINAL = new Set(["run.completed", "run.failed"]);

/**
 * Fetch-based SSE subscription with Last-Event-ID resume and bounded reconnect.
 * Cleans up its AbortController on unmount or when runId/enabled changes.
 */
export function useEventStream(runId: string | null | undefined, enabled = true): EventStreamState {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const [reconnecting, setReconnecting] = useState(false);
  const [ended, setEnded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastEventId, setLastEventId] = useState<number | null>(null);
  const cursorRef = useRef<number | null>(null);

  useEffect(() => {
    setEvents([]);
    setConnected(false);
    setReconnecting(false);
    setEnded(false);
    setError(null);
    setLastEventId(null);
    cursorRef.current = null;
    if (!runId || !enabled) return;
    const identity = loadIdentity();
    if (!identity) {
      setError("缺少登录身份，无法订阅事件流");
      return;
    }
    const controller = new AbortController();
    let stopped = false;
    let terminal = false;
    let attempt = 0;

    const connect = async () => {
      if (stopped || terminal) return;
      setReconnecting(attempt > 0);
      try {
        await consumeSse(
          `/api/v1/runs/${encodeURIComponent(runId)}/events?wait_s=25`,
          identity,
          {
            signal: controller.signal,
            lastEventId: cursorRef.current,
            onOpen: () => {
              setConnected(true);
              setReconnecting(false);
              setError(null);
            },
            onFrame: (frame) => {
              const event = parseEventFrame(frame);
              if (!event) return;
              const resumeId = event.id ?? (frame.id ? Number(frame.id) : undefined);
              if (resumeId !== undefined && !Number.isNaN(resumeId)) {
                cursorRef.current = resumeId;
                setLastEventId(resumeId);
              }
              setEvents((prev) => {
                const key = event.id !== undefined ? `id:${event.id}` : `seq:${event.seq}`;
                const exists = prev.some((e) => (event.id !== undefined ? e.id === event.id : e.seq === event.seq && e.kind === event.kind));
                void key;
                return exists ? prev : [...prev, event].sort((a, b) => (a.seq - b.seq) || ((a.id ?? 0) - (b.id ?? 0)));
              });
              if (TERMINAL.has(event.kind)) {
                terminal = true;
                setEnded(true);
                setConnected(false);
                setReconnecting(false);
                controller.abort();
              }
            },
          },
        );
        if (stopped || terminal) return;
        // Server closed a non-terminal poll window; resume from the persisted event id.
        attempt += 1;
        setConnected(false);
        setReconnecting(true);
        if (attempt <= 6) window.setTimeout(() => void connect(), 500);
        else setError("事件流多次重连未收到终态事件，请刷新或轮询兜底");
      } catch (err) {
        if (stopped || controller.signal.aborted) return;
        attempt += 1;
        setConnected(false);
        setReconnecting(true);
        setError(err instanceof Error ? err.message : String(err));
        if (attempt <= 6) window.setTimeout(() => void connect(), Math.min(5000, 500 * attempt));
      }
    };
    void connect();
    return () => {
      stopped = true;
      controller.abort();
    };
  }, [runId, enabled]);

  return { events, connected, reconnecting, ended, error, lastEventId };
}