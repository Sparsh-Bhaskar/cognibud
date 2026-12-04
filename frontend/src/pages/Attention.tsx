import { useRef, useState } from "react";
import { testApi, useMonitorControl, useVision } from "../api/client";
import type { AttentionState, Calibration, CalibrationStep, TestSummary } from "../api/types";
import { ACTIVITY_LABEL, ATTENTION_META, Button, Card, ScoreRing } from "../components/ui";

// --- audio cues (needed when the eyes are closed or the head is turned) -------------
let audioCtx: AudioContext | null = null;
function beep(freq = 880, ms = 180) {
  try {
    audioCtx ??= new AudioContext();
    const o = audioCtx.createOscillator();
    const g = audioCtx.createGain();
    o.frequency.value = freq;
    g.gain.value = 0.15;
    o.connect(g).connect(audioCtx.destination);
    o.start();
    o.stop(audioCtx.currentTime + ms / 1000);
  } catch {
    /* audio unavailable */
  }
}
function say(text: string) {
  try {
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(new SpeechSynthesisUtterance(text));
  } catch {
    /* speech unavailable: beeps still work */
  }
}
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function ensureMonitoring(running: boolean, start: () => Promise<unknown>) {
  if (!running) {
    await start();
    await sleep(3500); // camera + models start in ~3 s on the Nano
  }
}

// --- live status ------------------------------------------------------------------------
function LiveCard() {
  const vision = useVision();
  const { start, stop } = useMonitorControl();
  const v = vision.data;
  const running = v?.status?.monitor === "running";
  const s = v?.latest;
  const state = s?.state ?? "unknown";
  return (
    <Card
      title="Live"
      action={
        running ? (
          <Button variant="secondary" onClick={() => stop.mutate()}>Stop monitoring</Button>
        ) : (
          <Button onClick={() => start.mutate()} disabled={!v?.connected}>Start monitoring</Button>
        )
      }
    >
      <div className="flex items-center gap-6">
        <ScoreRing value={s?.score_smoothed ?? null} state={state} />
        <div className="space-y-2 text-sm">
          <span className={`inline-block rounded-full px-3 py-1 font-medium ${ATTENTION_META[state].color}`}>
            {ATTENTION_META[state].label}
          </span>
          <p className="text-slate-700">{s ? ACTIVITY_LABEL[s.activity] : "–"}{s && s.activity_seconds >= 2 ? ` · ${s.activity_seconds.toFixed(0)} s` : ""}</p>
          {s && (
            <p className="text-xs text-slate-500">
              eyes {s.eye_openness != null ? `${Math.round(s.eye_openness * 100)}% open` : "–"} · phone{" "}
              {s.phone_visible == null ? "n/a" : s.phone_visible ? "seen" : "not seen"}
              {s.head_yaw_deg != null && ` · yaw ${s.head_yaw_deg.toFixed(0)}° pitch ${s.head_pitch_deg?.toFixed(0)}°`}
            </p>
          )}
          {!v?.connected && <p className="text-xs text-rose-600">Vision service not connected.</p>}
        </div>
      </div>
    </Card>
  );
}

// --- calibration wizard -------------------------------------------------------------------
const STEPS: { step: CalibrationStep; seconds: number; title: string; how: string; go: string; done: string }[] = [
  { step: "screen", seconds: 5, title: "1 · Look at the screen", how: "Sit the way you normally study and look at the middle of the screen.", go: "Look at the screen", done: "Done." },
  { step: "closed", seconds: 4, title: "2 · Eyes closed", how: "Stay seated facing the screen. Close your eyes at the voice cue and keep them closed until the beep.", go: "Close your eyes now", done: "Open your eyes. Done." },
  { step: "notes", seconds: 6, title: "3 · Notes", how: "Look down at your notebook and read or write as you normally do.", go: "Look at your notes and read or write", done: "Done. You can look up." },
];

function CalibrationCard() {
  const vision = useVision();
  const { start, calibrate } = useMonitorControl();
  const cal = vision.data?.status?.calibration;
  const done = new Set(cal?.steps_done ?? []);
  const [busy, setBusy] = useState<CalibrationStep | null>(null);
  const [countdown, setCountdown] = useState<number | null>(null);
  const [last, setLast] = useState<Calibration | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function run(i: number) {
    const st = STEPS[i];
    setError(null);
    setBusy(st.step);
    try {
      await ensureMonitoring(vision.data?.status?.monitor === "running", () => start.mutateAsync());
      for (const n of [3, 2, 1]) {
        setCountdown(n);
        beep(660, 90);
        await sleep(800);
      }
      setCountdown(null);
      say(st.go);
      await sleep(1200); // give time to get into the pose
      beep(880);
      const res = await calibrate.mutateAsync({ step: st.step, seconds: st.seconds });
      beep(1320, 300);
      say(st.done);
      setLast(res);
    } catch (e) {
      beep(220, 400);
      setError((e as Error).message);
    } finally {
      setBusy(null);
      setCountdown(null);
    }
  }

  const warnings = (last ?? cal)?.warnings ?? [];
  return (
    <Card title="Calibration">
      <p className="mb-4 text-sm text-slate-600">
        Teaches Cognibud what <em>you</em> look like at the screen, with eyes closed and while working on notes. Do step 1 first.
        You'll get voice and beep cues, so you don't need to watch the screen.
      </p>
      <ol className="space-y-3">
        {STEPS.map((st, i) => (
          <li key={st.step} className="flex items-start justify-between gap-4 rounded-xl border border-slate-100 p-3">
            <div>
              <p className="text-sm font-medium text-slate-800">
                {st.title} {done.has(st.step) && <span className="text-emerald-600">✓</span>}
              </p>
              <p className="text-xs text-slate-500">{st.how}</p>
            </div>
            <Button
              variant={done.has(st.step) ? "secondary" : "primary"}
              disabled={busy !== null || (i > 0 && !done.has("screen"))}
              onClick={() => run(i)}
            >
              {busy === st.step ? (countdown ? `${countdown}…` : "Hold still…") : done.has(st.step) ? "Redo" : "Start"}
            </Button>
          </li>
        ))}
      </ol>
      {error && <p className="mt-3 text-sm text-rose-600">{error}</p>}
      {(last ?? cal)?.eye_model_accuracy != null && (
        <p className="mt-3 text-xs text-slate-600">
          Personal eye model: {Math.round(((last ?? cal)!.eye_model_accuracy ?? 0) * 100)}% accurate on your calibration
          (open vs closed eyes).
        </p>
      )}
      {warnings.length > 0 && (
        <ul className="mt-3 list-inside list-disc space-y-1 text-xs text-amber-700">
          {warnings.map((w) => <li key={w}>{w}</li>)}
        </ul>
      )}
    </Card>
  );
}

// --- guided test -----------------------------------------------------------------------
type Phase = { label: string; seconds: number; text: string; expect: AttentionState[] };
const PHASES: Phase[] = [
  { label: "screen", seconds: 20, text: "Look at the screen normally.", expect: ["focused"] },
  { label: "reading", seconds: 20, text: "Look down and read your notes.", expect: ["focused", "decreasing"] },
  { label: "writing", seconds: 20, text: "Write something in your notebook.", expect: ["focused", "decreasing"] },
  { label: "turned_left", seconds: 35, text: "Turn your head to the left, away from the screen, and keep it there.", expect: ["low", "distracted", "decreasing"] },
  { label: "screen_2", seconds: 10, text: "Look back at the screen.", expect: ["focused", "decreasing"] },
  { label: "turned_right", seconds: 35, text: "Now turn your head to the right and keep it there.", expect: ["low", "distracted", "decreasing"] },
  { label: "screen_3", seconds: 10, text: "Look back at the screen.", expect: ["focused", "decreasing"] },
  { label: "phone", seconds: 25, text: "Pick up your phone and use it, where the camera can see it.", expect: ["distracted", "low", "decreasing"] },
  { label: "eyes_closed", seconds: 15, text: "Put the phone down. Look at the screen and close your eyes until the beep.", expect: ["low", "decreasing"] },
  { label: "screen_4", seconds: 10, text: "Open your eyes and look at the screen.", expect: ["focused", "decreasing"] },
  { label: "away", seconds: 20, text: "Get up and step away from the desk. Come back at the beep.", expect: ["away", "low"] },
];
const TOTAL = PHASES.reduce((a, p) => a + p.seconds, 0);

function GuidedTestCard() {
  const vision = useVision();
  const { start } = useMonitorControl();
  const [running, setRunning] = useState(false);
  const [phase, setPhase] = useState<number | null>(null);
  const [left, setLeft] = useState(0);
  const [summary, setSummary] = useState<TestSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const abort = useRef(false);

  async function run() {
    setError(null);
    setSummary(null);
    abort.current = false;
    setRunning(true);
    try {
      await ensureMonitoring(vision.data?.status?.monitor === "running", () => start.mutateAsync());
      await testApi.start();
      say("Starting the attention test. Follow the voice instructions.");
      await sleep(3500);
      for (let i = 0; i < PHASES.length && !abort.current; i++) {
        const p = PHASES[i];
        setPhase(i);
        beep(880);
        say(p.text);
        await testApi.label(p.label);
        for (let t = p.seconds; t > 0 && !abort.current; t--) {
          setLeft(t);
          await sleep(1000);
        }
      }
      beep(1320, 400);
      say(abort.current ? "Test stopped." : "Test complete. Thank you.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      try {
        setSummary(await testApi.stop());
      } catch (e) {
        setError((e as Error).message);
      }
      setRunning(false);
      setPhase(null);
    }
  }

  const byLabel = new Map(summary?.phases.map((p) => [p.label, p]));
  return (
    <Card
      title={`Guided accuracy test (about ${Math.round(TOTAL / 60)} min)`}
      action={
        running ? (
          <Button variant="secondary" onClick={() => (abort.current = true)}>Stop test</Button>
        ) : (
          <Button onClick={run} disabled={!vision.data?.connected}>Start test</Button>
        )
      }
    >
      {phase !== null ? (
        <div className="rounded-xl bg-brand-50 p-6 text-center">
          <p className="text-xs uppercase tracking-wide text-brand-700">Step {phase + 1} of {PHASES.length}</p>
          <p className="mt-2 text-xl font-semibold text-slate-900">{PHASES[phase].text}</p>
          <p className="mt-2 text-4xl font-semibold tabular-nums text-brand-700">{left}</p>
        </div>
      ) : (
        <p className="text-sm text-slate-600">
          Spoken instructions walk you through the screen, notes, head turns, phone, eyes closed and leaving the desk. Every
          sample is saved with the step you were doing (numbers only, on the Data partition), so the results below are
          checked against what you were actually doing. Calibrate first and keep your phone nearby.
        </p>
      )}
      {error && <p className="mt-3 text-sm text-rose-600">{error}</p>}
      {summary && summary.phases.length > 0 && (
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="text-slate-500">
              <tr><th className="py-1">Step</th><th>Expected</th><th>Detected states</th><th>Activities</th><th>Result</th></tr>
            </thead>
            <tbody>
              {PHASES.map((p) => {
                const r = byLabel.get(p.label);
                if (!r) return null;
                const ok = p.expect.reduce((a, s) => a + (r.states[s] ?? 0), 0);
                return (
                  <tr key={p.label} className="border-t border-slate-100 align-top">
                    <td className="py-1.5 font-medium text-slate-700">{p.label}</td>
                    <td className="text-slate-500">{p.expect.join(" / ")}</td>
                    <td>{Object.entries(r.states).map(([k, v]) => `${k} ${Math.round(v * 100)}%`).join(", ")}</td>
                    <td className="text-slate-500">{Object.entries(r.activities).map(([k, v]) => `${k} ${Math.round(v * 100)}%`).join(", ")}</td>
                    <td className={ok >= 0.6 ? "text-emerald-600" : "text-rose-600"}>{ok >= 0.6 ? "✓" : "✗"} {Math.round(ok * 100)}%</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="mt-2 text-[11px] text-slate-400">Saved to {summary.file} ({summary.samples} samples)</p>
        </div>
      )}
    </Card>
  );
}

export default function Attention() {
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Attention monitoring</h1>
        <p className="mt-1 text-sm text-slate-500">
          Estimated engagement from the camera on the Jetson: an approximate indicator, not a measure of understanding.
        </p>
      </header>
      <div className="grid gap-6 lg:grid-cols-2">
        <LiveCard />
        <CalibrationCard />
      </div>
      <GuidedTestCard />
    </div>
  );
}
