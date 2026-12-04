import { useState } from "react";
import { Link } from "react-router";
import { useAppSettings, useHistory, useSessionDetail, useToday } from "../api/client";
import type { SessionView } from "../api/types";
import { EngagementChart, StateBreakdown } from "../components/EngagementChart";
import { fmtDuration, SessionCard, useCurrentSession } from "../components/session";
import { Card } from "../components/ui";

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div>
      <p className="text-xs text-slate-500">{label}</p>
      <p className="text-2xl font-semibold tabular-nums text-slate-900">{value}</p>
      {hint && <p className="text-xs text-slate-500">{hint}</p>}
    </div>
  );
}

export function TodayCard({ className = "" }: { className?: string }) {
  const today = useToday();
  const t = today.data;
  const attentivePct = t && t.monitored_seconds > 0 ? Math.round((t.attentive_seconds / t.monitored_seconds) * 100) : null;
  return (
    <Card title="Today" className={className} action={<Link to="/productivity" className="text-xs font-medium text-brand-700 hover:underline">History</Link>}>
      {!t ? (
        <p className="text-sm text-slate-500">{today.isError ? "Unavailable" : "Loading…"}</p>
      ) : (
        <div className="grid grid-cols-2 gap-5">
          <Stat label="Study time" value={fmtDuration(t.focus_seconds)} hint={`${t.sessions} session${t.sessions === 1 ? "" : "s"}`} />
          <Stat label="Pomodoros" value={String(t.pomodoros_completed)} />
          <Stat label="Avg engagement" value={t.avg_score == null ? "–" : String(Math.round(t.avg_score * 100))} hint={attentivePct == null ? undefined : `${attentivePct}% attentive`} />
          <Stat label="Alerts" value={String(t.alerts)} hint={t.low_seconds > 0 ? `${fmtDuration(t.low_seconds)} low attention` : undefined} />
        </div>
      )}
    </Card>
  );
}

function when(s: SessionView) {
  const d = new Date(s.started_at);
  const today = new Date().toDateString() === d.toDateString();
  return `${today ? "Today" : d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })}, ${d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
}

function SessionDetailCard({ id }: { id: string }) {
  const current = useCurrentSession();
  const live = current.data?.id === id;
  const detail = useSessionDetail(id, live);
  const settings = useAppSettings();
  const d = detail.data;
  if (!d) return <Card title="Session"><p className="text-sm text-slate-500">{detail.isError ? "Couldn't load this session." : "Loading…"}</p></Card>;
  const s = d.session;
  const attentive = s.monitored_seconds > 0 ? Math.round(((s.focused_seconds + s.decreasing_seconds) / s.monitored_seconds) * 100) : null;
  return (
    <Card title={`${s.title ?? "Study session"} · ${when(s)}${live ? " · live" : ""}`}>
      <div className="grid gap-5 sm:grid-cols-4">
        <Stat label="Focus time" value={fmtDuration(s.focus_seconds)} hint={`${fmtDuration(s.break_seconds)} on breaks`} />
        <Stat label="Pomodoros" value={String(s.pomodoros_completed)} hint={`${s.focus_minutes}/${s.short_break_minutes} min`} />
        <Stat label="Avg engagement" value={s.avg_score == null ? "–" : String(Math.round(s.avg_score * 100))} hint={attentive == null ? "camera off" : `${attentive}% attentive`} />
        <Stat label="Alerts" value={String(s.alerts_count)} />
      </div>
      {s.monitored_seconds > 0 && (
        <div className="mt-6">
          <p className="mb-2 text-xs font-medium text-slate-500">Time by attention state ({fmtDuration(s.monitored_seconds)} tracked)</p>
          <StateBreakdown
            parts={{ focused: s.focused_seconds, decreasing: s.decreasing_seconds, low: s.low_seconds, distracted: s.distracted_seconds, away: s.away_seconds, unknown: 0 }}
          />
        </div>
      )}
      <div className="mt-6">
        <p className="mb-2 text-xs font-medium text-slate-500">Engagement over time</p>
        <EngagementChart buckets={d.buckets} alerts={d.alerts} threshold={settings.data?.alerts.low_score_threshold ?? 0.5} />
      </div>
      {d.alerts.length > 0 && (
        <div className="mt-6">
          <p className="mb-2 text-xs font-medium text-slate-500">Alerts</p>
          <ul className="divide-y divide-slate-100 text-sm">
            {d.alerts.map((a) => (
              <li key={a.id} className="flex gap-3 py-2">
                <span className="w-20 shrink-0 tabular-nums text-slate-500">{new Date(a.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>
                <span className="text-slate-700">{a.message}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}

export default function Productivity() {
  const history = useHistory();
  const [selected, setSelected] = useState<string | null>(null);
  const rows = history.data ?? [];
  const sel = selected ?? rows[0]?.id ?? null;

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Productivity</h1>
        <p className="mt-1 text-sm text-slate-500">
          Pomodoro sessions and how your attention went. Durations and alerts are set in{" "}
          <Link to="/settings" className="font-medium text-brand-700 hover:underline">Settings</Link>.
        </p>
      </header>

      <div className="grid gap-6 lg:grid-cols-3">
        <SessionCard className="lg:col-span-2" />
        <TodayCard />
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card title="Session history" className="lg:col-span-1">
          {rows.length === 0 ? (
            <p className="text-sm text-slate-500">{history.isLoading ? "Loading…" : "No sessions yet. Start one above."}</p>
          ) : (
            <ul className="-mx-2 max-h-[34rem] space-y-1 overflow-y-auto">
              {rows.map((s) => (
                <li key={s.id}>
                  <button
                    onClick={() => setSelected(s.id)}
                    className={`w-full rounded-lg px-3 py-2.5 text-left transition ${sel === s.id ? "bg-brand-50" : "hover:bg-slate-50"}`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-sm font-medium text-slate-900">{s.title ?? "Study session"}</span>
                      {s.status === "active" && <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700 uppercase">live</span>}
                    </div>
                    <p className="text-xs text-slate-500">
                      {when(s)} · {fmtDuration(s.focus_seconds)} · {s.pomodoros_completed} 🍅
                      {s.avg_score != null && ` · ${Math.round(s.avg_score * 100)} avg`}
                    </p>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>
        <div className="lg:col-span-2">{sel ? <SessionDetailCard id={sel} /> : <Card title="Session"><p className="text-sm text-slate-500">Select a session.</p></Card>}</div>
      </div>
    </div>
  );
}
