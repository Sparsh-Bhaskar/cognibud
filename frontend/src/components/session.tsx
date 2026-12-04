import { useState } from "react";
import { useAppSettings, useSession, useSessionControl, useVision } from "../api/client";
import { useLive } from "../api/live";
import type { Phase, SessionView } from "../api/types";
import { ACTIVITY_LABEL, ATTENTION_META, Button, Card } from "./ui";

export function fmtClock(seconds: number) {
  const s = Math.max(0, Math.round(seconds));
  const m = Math.floor(s / 60);
  return `${String(m).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

export function fmtDuration(seconds: number) {
  const m = Math.round(seconds / 60);
  if (m < 1) return seconds > 0 ? "< 1 min" : "0 min";
  const h = Math.floor(m / 60);
  return h ? `${h} h ${m % 60} min` : `${m} min`;
}

export const PHASE_META: Record<Phase, { label: string; ring: string; text: string; chip: string }> = {
  focus: { label: "Focus", ring: "#4f46e5", text: "text-brand-700", chip: "bg-brand-50 text-brand-700" },
  short_break: { label: "Short break", ring: "#0d9488", text: "text-teal-700", chip: "bg-teal-50 text-teal-700" },
  long_break: { label: "Long break", ring: "#0d9488", text: "text-teal-700", chip: "bg-teal-50 text-teal-700" },
};

/** Live session, pushed by the backend; falls back to polling while the WebSocket is down. */
export function useCurrentSession() {
  const { connected } = useLive();
  return useSession(connected ? false : 2000);
}

function TimerRing({ s }: { s: SessionView }) {
  const r = 88;
  const c = 2 * Math.PI * r;
  const frac = s.phase_seconds > 0 ? s.phase_remaining / s.phase_seconds : 0;
  const meta = PHASE_META[s.phase];
  return (
    <div className="relative size-52 shrink-0">
      <svg viewBox="0 0 200 200" className="size-full -rotate-90">
        <circle cx="100" cy="100" r={r} fill="none" stroke="#eef2f7" strokeWidth="10" />
        <circle
          cx="100"
          cy="100"
          r={r}
          fill="none"
          stroke={meta.ring}
          strokeOpacity={s.paused ? 0.4 : 1}
          strokeWidth="10"
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={c * (1 - frac)}
          style={{ transition: "stroke-dashoffset 1s linear" }}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className={`text-xs font-semibold tracking-wide uppercase ${meta.text}`}>{meta.label}</span>
        <span className="text-5xl font-semibold tabular-nums text-slate-900">{fmtClock(s.phase_remaining)}</span>
        <span className="mt-1 text-xs text-slate-500">
          {s.waiting ? "ready when you are" : s.paused ? "paused" : s.phase === "focus" ? `Pomodoro ${s.pomodoro_number}` : "relax, stretch, hydrate"}
        </span>
      </div>
    </div>
  );
}

function LiveLine({ s }: { s: SessionView }) {
  if (!s.camera) return <p className="text-xs text-slate-500">Timer only: camera monitoring is off for this session.</p>;
  if (s.monitoring_error) return <p className="text-xs text-amber-600">{s.monitoring_error}</p>;
  if (s.phase !== "focus") return <p className="text-xs text-slate-500">Camera is off during breaks.</p>;
  if (s.paused) return <p className="text-xs text-slate-500">Camera is off while paused.</p>;
  if (!s.monitoring || !s.live) return <p className="text-xs text-slate-500">Starting the camera…</p>;
  const meta = ATTENTION_META[s.live.state];
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
      <span className={`rounded-full px-2.5 py-0.5 font-medium ${meta.color}`}>{meta.label}</span>
      <span className="tabular-nums">engagement {Math.round(s.live.score * 100)}</span>
      <span>· {ACTIVITY_LABEL[s.live.activity]}</span>
    </div>
  );
}

function StartForm() {
  const settings = useAppSettings();
  const vision = useVision();
  const { start } = useSessionControl();
  const [title, setTitle] = useState("");
  const [camera, setCamera] = useState<boolean | null>(null);
  const p = settings.data?.pomodoro;
  const cam = camera ?? settings.data?.camera_during_sessions ?? true;
  const jetson = vision.data?.connected;

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        start.mutate({ title: title || undefined, camera: cam });
      }}
    >
      <div>
        <label htmlFor="title" className="mb-1 block text-xs font-medium text-slate-500">What are you studying? (optional)</label>
        <input
          id="title"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="e.g. Organic chemistry, chapter 4"
          maxLength={120}
          className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-brand-500 focus:ring-2 focus:ring-brand-100"
        />
      </div>
      <label className="flex items-start gap-2.5 text-sm text-slate-700">
        <input type="checkbox" className="mt-0.5 size-4 accent-brand-600" checked={cam} onChange={(e) => setCamera(e.target.checked)} />
        <span>
          Track my attention with the camera during focus time
          <span className="block text-xs text-slate-500">
            {cam && !jetson ? "Jetson not connected right now: the timer works, attention tracking starts when it connects." : "Only numbers are stored, never images. Camera is off during breaks."}
          </span>
        </span>
      </label>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" disabled={start.isPending}>{start.isPending ? "Starting…" : "Start studying"}</Button>
        {p && (
          <span className="text-xs text-slate-500">
            {p.focus_minutes} min focus · {p.short_break_minutes} min break · long break every {p.long_break_every}
          </span>
        )}
      </div>
      {start.error && <p className="text-sm text-rose-600">{(start.error as Error).message}</p>}
    </form>
  );
}

function Controls({ s }: { s: SessionView }) {
  const c = useSessionControl();
  const busy = c.pause.isPending || c.resume.isPending || c.skip.isPending || c.end.isPending;
  const error = (c.pause.error ?? c.resume.error ?? c.skip.error ?? c.end.error) as Error | null;
  const isBreak = s.phase !== "focus";
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {s.paused ? (
          <Button onClick={() => c.resume.mutate()} disabled={busy}>
            {s.waiting ? (isBreak ? "Start break" : "Start focus") : "Resume"}
          </Button>
        ) : (
          <Button variant="secondary" onClick={() => c.pause.mutate()} disabled={busy}>Pause</Button>
        )}
        <Button variant="secondary" onClick={() => c.skip.mutate()} disabled={busy}>
          {isBreak ? "Skip break" : "Skip to break"}
        </Button>
        <Button
          variant="secondary"
          onClick={() => window.confirm("End this study session?") && c.end.mutate()}
          disabled={busy}
          className="text-rose-700"
        >
          End session
        </Button>
      </div>
      {error && <p className="text-sm text-rose-600">{error.message}</p>}
    </div>
  );
}

export function SessionCard({ className = "" }: { className?: string }) {
  const session = useCurrentSession();
  const s = session.data;
  return (
    <Card
      title={s ? (s.title ?? "Study session") : "Start a study session"}
      className={className}
      action={s && <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${PHASE_META[s.phase].chip}`}>{s.pomodoros_completed} Pomodoro{s.pomodoros_completed === 1 ? "" : "s"} done</span>}
    >
      {s ? (
        <div className="flex flex-col items-center gap-6 sm:flex-row">
          <TimerRing s={s} />
          <div className="w-full flex-1 space-y-4">
            <dl className="grid grid-cols-3 gap-3 text-center sm:text-left">
              <div>
                <dt className="text-xs text-slate-500">Focus time</dt>
                <dd className="text-lg font-semibold tabular-nums text-slate-900">{fmtDuration(s.focus_seconds)}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Avg engagement</dt>
                <dd className="text-lg font-semibold tabular-nums text-slate-900">{s.avg_score == null ? "–" : Math.round(s.avg_score * 100)}</dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Alerts</dt>
                <dd className="text-lg font-semibold tabular-nums text-slate-900">{s.alerts_count}</dd>
              </div>
            </dl>
            <LiveLine s={s} />
            <Controls s={s} />
          </div>
        </div>
      ) : session.isLoading ? (
        <p className="text-sm text-slate-500">Loading…</p>
      ) : (
        <StartForm />
      )}
    </Card>
  );
}
