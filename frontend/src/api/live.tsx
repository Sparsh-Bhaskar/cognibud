import { useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import type { LiveEvent, SessionView } from "./types";
import { ackAlert } from "./client";

// One WebSocket per tab. The backend pushes the session every second, plus alerts and
// Pomodoro phase changes. Pushed messages are not throttled in background tabs, unlike timers.

export interface Toast {
  id: string;
  tone: "alert" | "phase";
  title: string;
  message: string;
  alertId?: number;
}

interface LiveCtx {
  connected: boolean;
  toasts: Toast[];
  dismiss: (id: string) => void;
}

const Ctx = createContext<LiveCtx>({ connected: false, toasts: [], dismiss: () => {} });
export const useLive = () => useContext(Ctx);

let audio: AudioContext | null = null;
export function chime(kind: "alert" | "phase") {
  try {
    audio ??= new AudioContext();
    const notes = kind === "alert" ? [660, 520] : [523, 659, 784];
    notes.forEach((f, i) => {
      const o = audio!.createOscillator();
      const g = audio!.createGain();
      const t = audio!.currentTime + i * 0.18;
      o.frequency.value = f;
      o.type = "sine";
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.25, t + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.3);
      o.connect(g).connect(audio!.destination);
      o.start(t);
      o.stop(t + 0.32);
    });
  } catch {
    /* audio unavailable */
  }
}

const ALERT_TITLE: Record<string, string> = {
  low_attention: "Focus check",
  distracted: "Distraction",
  away: "Are you still there?",
};

export function LiveProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const [connected, setConnected] = useState(false);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const lastPhase = useRef<string | null>(null);

  const push = useCallback((t: Toast) => {
    setToasts((ts) => [...ts.slice(-3), t]);
    if (t.tone === "phase") setTimeout(() => setToasts((ts) => ts.filter((x) => x.id !== t.id)), 12000);
  }, []);

  const dismiss = useCallback((id: string) => {
    setToasts((ts) => {
      const t = ts.find((x) => x.id === id);
      if (t?.alertId) ackAlert(t.alertId).catch(() => {});
      return ts.filter((x) => x.id !== id);
    });
  }, []);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let delay = 1000;
    let closed = false;

    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/api/ws`);
      ws.onopen = () => {
        setConnected(true);
        delay = 1000;
      };
      ws.onmessage = (m) => {
        const ev = JSON.parse(m.data) as LiveEvent;
        if (ev.type === "session") {
          const s = ev.data as SessionView | null;
          qc.setQueryData(["session"], s);
          const key = s ? `${s.id}:${s.phase}:${s.pomodoros_completed}` : null;
          if (key !== lastPhase.current) {
            lastPhase.current = key;
            qc.invalidateQueries({ queryKey: ["today"] });
            qc.invalidateQueries({ queryKey: ["history"] });
          }
        } else if (ev.type === "alert") {
          const a = ev.data;
          push({ id: `a${a.id}`, tone: "alert", title: ALERT_TITLE[a.kind] ?? "Cognibud", message: a.message, alertId: a.id });
          chime("alert");
          qc.invalidateQueries({ queryKey: ["alerts"] });
        } else if (ev.type === "phase") {
          push({ id: `p${Date.now()}`, tone: "phase", title: ev.data.title, message: ev.data.message });
          chime("phase");
        }
      };
      ws.onclose = () => {
        setConnected(false);
        if (!closed) {
          retry = setTimeout(connect, delay);
          delay = Math.min(delay * 2, 10000);
        }
      };
    };
    connect();
    return () => {
      closed = true;
      clearTimeout(retry);
      ws?.close();
    };
  }, [qc, push]);

  return <Ctx.Provider value={{ connected, toasts, dismiss }}>{children}</Ctx.Provider>;
}

export function Toasts() {
  const { toasts, dismiss } = useLive();
  return (
    <div className="pointer-events-none fixed right-4 bottom-4 z-50 flex w-80 flex-col gap-2" aria-live="polite">
      {toasts.map((t) => (
        <div
          key={t.id}
          role={t.tone === "alert" ? "alert" : "status"}
          className={`pointer-events-auto rounded-xl border bg-white p-4 shadow-lg ${
            t.tone === "alert" ? "border-amber-200" : "border-brand-100"
          }`}
        >
          <div className="flex items-start gap-3">
            <span className={`mt-1 size-2.5 shrink-0 rounded-full ${t.tone === "alert" ? "bg-amber-500" : "bg-brand-500"}`} />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-semibold text-slate-900">{t.title}</p>
              <p className="mt-0.5 text-sm text-slate-600">{t.message}</p>
            </div>
            <button onClick={() => dismiss(t.id)} className="-m-1 rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700" aria-label="Dismiss">
              ✕
            </button>
          </div>
          {t.tone === "alert" && (
            <button onClick={() => dismiss(t.id)} className="mt-3 w-full rounded-lg bg-slate-900 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700">
              Got it, back to work
            </button>
          )}
        </div>
      ))}
    </div>
  );
}
