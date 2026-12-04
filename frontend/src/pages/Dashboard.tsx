import { useHealth, useMonitorControl, useSystemStatus, useVision } from "../api/client";
import type { ModuleState, VisionConnection } from "../api/types";
import { Link } from "react-router";
import { ACTIVITY_LABEL, ATTENTION_META, Button, Card, Meter, ScoreRing, StatusPill } from "../components/ui";
import { SessionCard, useCurrentSession } from "../components/session";
import { TodayCard } from "./Productivity";

function greeting() {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

function visionState(v: VisionConnection | undefined): ModuleState {
  if (!v) return "offline";
  if (v.mode === "disabled") return "disabled";
  if (!v.connected) return "offline";
  return v.status?.monitor === "error" ? "degraded" : "ok";
}

function ConnectionCard() {
  const health = useHealth();
  const vision = useVision();
  const v = vision.data;
  const simulated = v?.health?.source === "mock";

  return (
    <Card title="Connections">
      <ul className="divide-y divide-slate-100">
        <li className="flex items-center justify-between py-3 first:pt-0">
          <div>
            <p className="text-sm font-medium text-slate-900">Laptop backend</p>
            <p className="text-xs text-slate-500">{health.isSuccess ? `FastAPI v${health.data.version}` : "not reachable"}</p>
          </div>
          <StatusPill state={health.isSuccess ? "ok" : "offline"} />
        </li>
        <li className="flex items-center justify-between py-3 last:pb-0">
          <div className="min-w-0">
            <p className="flex items-center gap-2 text-sm font-medium text-slate-900">
              Vision service
              {simulated && (
                <span className="rounded bg-violet-50 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-violet-700">
                  Simulated
                </span>
              )}
            </p>
            <p className="truncate text-xs text-slate-500">
              {!v
                ? "waiting for backend…"
                : v.mode === "disabled"
                  ? "disabled in backend config"
                  : v.connected
                    ? `${v.url} · ${v.latency_ms ?? "–"} ms · source: ${v.health?.source}`
                    : `${v.url} · ${v.last_error ?? "connecting…"}`}
            </p>
            {v?.connected && v.clock_offset_s != null && Math.abs(v.clock_offset_s) > 60 && (
              <p className="text-xs text-amber-600">
                Device clock is off by {Math.round(Math.abs(v.clock_offset_s) / 60)} min (no internet/NTP). Data is timestamped by the laptop.
              </p>
            )}
          </div>
          <StatusPill state={health.isSuccess ? visionState(v) : "offline"} />
        </li>
      </ul>
    </Card>
  );
}

function EngagementCard() {
  const vision = useVision();
  const { start, stop } = useMonitorControl();
  const v = vision.data;
  const running = v?.status?.monitor === "running";
  const s = v?.latest;
  const state = s?.state ?? "unknown";
  const meta = ATTENTION_META[state];
  const error = (start.error ?? stop.error) as Error | null;
  const st = v?.status;
  const stats = (st?.source_stats ?? {}) as Record<string, number | string | undefined>;
  const isCamera = v?.health?.source === "camera";
  const inSession = !!useCurrentSession().data;

  return (
    <Card
      title="Live engagement"
      className="lg:col-span-2"
      action={
        inSession ? (
          <Link to="/attention" className="inline-flex items-center rounded-lg border border-slate-200 px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
            Calibration & test
          </Link>
        ) : running ? (
          <div className="flex gap-2">
            <Link to="/attention" className="inline-flex items-center rounded-lg border border-slate-200 px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
              {st?.calibrated ? "Calibration & test" : "Calibrate"}
            </Link>
            <Button variant="secondary" onClick={() => stop.mutate()} disabled={stop.isPending}>
              Stop monitoring
            </Button>
          </div>
        ) : (
          <Button onClick={() => start.mutate()} disabled={!v?.connected || start.isPending}>
            Test the camera
          </Button>
        )
      }
    >
      <div className="flex flex-col items-center gap-6 sm:flex-row sm:items-center">
        <ScoreRing value={s?.score_smoothed ?? null} state={state} />
        <div className="w-full flex-1 space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <span className={`rounded-full px-3 py-1 text-sm font-medium ${meta.color}`}>{meta.label}</span>
            {s && (
              <span className="text-xs text-slate-500">
                {ACTIVITY_LABEL[s.activity]}
                {s.activity_seconds >= 2 && ` · ${s.activity_seconds.toFixed(0)} s`} · {s.blink_count} blinks
              </span>
            )}
          </div>
          <div className="grid gap-3 sm:grid-cols-3">
            <Meter label="Presence (10 s)" value={s?.presence_ratio ?? null} />
            <Meter label="Eye openness" value={s?.eye_openness ?? null} />
            <Meter label="Gaze on screen" value={s?.gaze_on_screen ?? null} />
          </div>
          {running && isCamera && (
            <p className="text-xs text-slate-500">
              {stats.analysis_fps ?? "–"} fps analysed · face {stats.detect_ms ?? "–"} ms · landmarks {stats.landmarks_ms ?? "–"} ms
              {s?.ear != null && ` · EAR ${s.ear.toFixed(2)}`}
              {s?.head_yaw_deg != null && ` · yaw ${s.head_yaw_deg.toFixed(0)}° pitch ${s.head_pitch_deg?.toFixed(0)}°`}
            </p>
          )}
          {running && !st?.calibrated && (
            <p className="text-xs text-amber-600">
              Not calibrated: using default thresholds. Open Calibrate to set up your screen, eyes-closed and notes poses.
            </p>
          )}
          <p className="text-xs text-slate-400">
            {!v?.connected
              ? "Vision service not connected — every other feature keeps working."
              : inSession
                ? "The camera is controlled by your study session: on during focus time, off during breaks."
                : running
                ? `Session ${v.status?.session_id} · ${v.status?.effective_hz ?? "–"} Hz · estimated engagement, not a measure of understanding`
                : "Monitoring is idle. It starts automatically when you start a study session."}
          </p>
          {error && <p className="text-xs text-rose-600">{error.message}</p>}
        </div>
      </div>
    </Card>
  );
}

function ModulesCard() {
  const status = useSystemStatus();
  const modules = status.data ? Object.entries(status.data.modules) : [];
  return (
    <Card title="System modules" className="lg:col-span-3">
      {status.isError ? (
        <p className="text-sm text-slate-500">Status unavailable — backend offline.</p>
      ) : (
        <ul className="grid gap-x-8 gap-y-1 sm:grid-cols-2 lg:grid-cols-3">
          {modules.map(([key, m]) => (
            <li key={key} className="flex items-center justify-between gap-3 border-b border-slate-100 py-2.5">
              <div className="min-w-0">
                <p className="text-sm font-medium text-slate-800">{m.name}</p>
                <p className="truncate text-xs text-slate-500" title={m.detail ?? ""}>{m.detail}</p>
              </div>
              <StatusPill state={m.state} />
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}


export default function Dashboard() {
  const today = new Date().toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
  return (
    <div className="space-y-6">
      <header>
        <p className="text-sm text-slate-500">{today}</p>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">{greeting()} 👋</h1>
        <p className="mt-1 text-sm text-slate-500">Here's how your study setup looks right now.</p>
      </header>

      <div className="grid gap-6 lg:grid-cols-3">
        <SessionCard className="lg:col-span-2" />
        <TodayCard />
        <EngagementCard />
        <ConnectionCard />
        <ModulesCard />
      </div>
    </div>
  );
}
