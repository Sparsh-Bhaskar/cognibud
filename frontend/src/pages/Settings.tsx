import { useEffect, useState, type ReactNode } from "react";
import { useAppSettings, useSaveSettings } from "../api/client";
import { chime } from "../api/live";
import type { AppSettings } from "../api/types";
import { Button, Card } from "../components/ui";

function Num({ label, value, onChange, min, max, step = 1, unit, hint }: {
  label: string; value: number; onChange: (v: number) => void; min: number; max: number; step?: number; unit: string; hint?: string;
}) {
  return (
    <label className="block">
      <span className="text-sm font-medium text-slate-700">{label}</span>
      <span className="mt-1 flex items-center gap-2">
        <input
          type="number"
          value={value}
          min={min}
          max={max}
          step={step}
          onChange={(e) => onChange(Number(e.target.value))}
          className="w-24 rounded-lg border border-slate-200 px-3 py-1.5 text-sm tabular-nums outline-none focus:border-brand-500 focus:ring-2 focus:ring-brand-100"
        />
        <span className="text-sm text-slate-500">{unit}</span>
      </span>
      {hint && <span className="mt-1 block text-xs text-slate-500">{hint}</span>}
    </label>
  );
}

function Toggle({ label, checked, onChange, hint }: { label: string; checked: boolean; onChange: (v: boolean) => void; hint?: ReactNode }) {
  return (
    <label className="flex items-start gap-2.5">
      <input type="checkbox" className="mt-0.5 size-4 accent-brand-600" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span>
        <span className="text-sm font-medium text-slate-700">{label}</span>
        {hint && <span className="block text-xs text-slate-500">{hint}</span>}
      </span>
    </label>
  );
}

export default function Settings() {
  const remote = useAppSettings();
  const save = useSaveSettings();
  const [s, setS] = useState<AppSettings | null>(null);
  useEffect(() => {
    if (remote.data && !s) setS(remote.data);
  }, [remote.data, s]);

  if (!s) return <p className="text-sm text-slate-500">{remote.isError ? "Settings unavailable — backend offline." : "Loading…"}</p>;
  const p = s.pomodoro;
  const a = s.alerts;
  const setP = (k: Partial<typeof p>) => setS({ ...s, pomodoro: { ...p, ...k } });
  const setA = (k: Partial<typeof a>) => setS({ ...s, alerts: { ...a, ...k } });
  const dirty = JSON.stringify(s) !== JSON.stringify(remote.data);

  return (
    <form
      className="space-y-6"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(s, { onSuccess: (v) => setS(v) });
      }}
    >
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Settings</h1>
          <p className="mt-1 text-sm text-slate-500">Pomodoro changes apply to your next session. Alert changes apply immediately.</p>
        </div>
        <div className="flex items-center gap-3">
          {save.isSuccess && !dirty && <span className="text-sm text-emerald-700">Saved</span>}
          {save.error && <span className="text-sm text-rose-600">{(save.error as Error).message}</span>}
          <Button variant="secondary" type="button" disabled={!dirty} onClick={() => setS(remote.data ?? s)}>Discard</Button>
          <Button type="submit" disabled={!dirty || save.isPending}>Save changes</Button>
        </div>
      </header>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Pomodoro timer">
          <div className="grid grid-cols-2 gap-5">
            <Num label="Focus" value={p.focus_minutes} onChange={(v) => setP({ focus_minutes: v })} min={1} max={180} unit="min" />
            <Num label="Short break" value={p.short_break_minutes} onChange={(v) => setP({ short_break_minutes: v })} min={1} max={60} unit="min" />
            <Num label="Long break" value={p.long_break_minutes} onChange={(v) => setP({ long_break_minutes: v })} min={1} max={120} unit="min" />
            <Num label="Long break every" value={p.long_break_every} onChange={(v) => setP({ long_break_every: v })} min={1} max={12} unit="Pomodoros" />
          </div>
          <div className="mt-5 space-y-3">
            <Toggle label="Start breaks automatically" checked={p.auto_start_breaks} onChange={(v) => setP({ auto_start_breaks: v })} />
            <Toggle label="Start the next focus phase automatically" checked={p.auto_start_focus} onChange={(v) => setP({ auto_start_focus: v })} hint="Off: after a break the timer waits until you press Start focus." />
          </div>
        </Card>

        <Card title="Attention alerts">
          <div className="space-y-5">
            <Toggle label="Alert me when my attention drops" checked={a.enabled} onChange={(v) => setA({ enabled: v })} hint="Only during focus time. Never during breaks or while paused." />
            <div className="grid grid-cols-2 gap-5">
              <Num label="Low-attention threshold" value={Math.round(a.low_score_threshold * 100)} onChange={(v) => setA({ low_score_threshold: v / 100 })} min={0} max={100} unit="/ 100" hint="Engagement below this counts as low." />
              <Num label="…for at least" value={a.low_seconds} onChange={(v) => setA({ low_seconds: v })} min={5} max={600} unit="seconds" />
              <Num label="Away alert after" value={a.away_alert_seconds} onChange={(v) => setA({ away_alert_seconds: v })} min={5} max={3600} unit="seconds" />
              <Num label="Quiet time between alerts" value={a.cooldown_seconds} onChange={(v) => setA({ cooldown_seconds: v })} min={0} max={3600} unit="seconds" />
              <Num label="Remind again after" value={a.repeat_seconds} onChange={(v) => setA({ repeat_seconds: v })} min={30} max={3600} unit="seconds" hint="If the same distraction continues." />
            </div>
            <Toggle
              label="Alert right away for phone or looking away"
              checked={a.distracted_alerts}
              onChange={(v) => setA({ distracted_alerts: v })}
              hint="The camera already waits 5 s for a phone and 25 s for looking away."
            />
          </div>
        </Card>

        <Card title="Notifications & camera">
          <div className="space-y-4">
            <Toggle
              label="Ubuntu desktop notifications"
              checked={s.desktop_notifications}
              onChange={(v) => setS({ ...s, desktop_notifications: v })}
              hint="Shown even when the browser is minimised. The dashboard also shows a pop-up and plays a sound."
            />
            <Toggle
              label="Track attention with the camera by default"
              checked={s.camera_during_sessions}
              onChange={(v) => setS({ ...s, camera_during_sessions: v })}
              hint="You can still switch it off per session. The camera only runs during focus time."
            />
            <button type="button" onClick={() => chime("alert")} className="text-sm font-medium text-brand-700 hover:underline">
              Play the alert sound
            </button>
          </div>
        </Card>

        <Card title="Coming later">
          <ul className="list-disc space-y-1 pl-5 text-sm text-slate-500">
            <li>Camera thresholds (Jetson) — Phase 7</li>
            <li>Choosing the local answer model — set in backend/.env for now</li>
          </ul>
        </Card>
      </div>
    </form>
  );
}
