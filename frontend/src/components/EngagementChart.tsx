import { useCallback, useMemo, useRef, useState } from "react";
import type { AlertView, AttentionState, BucketView } from "../api/types";
import { ACTIVITY_LABEL, ATTENTION_META } from "./ui";

// Engagement score over a session (one series → no legend box; the card title names it),
// with an attention-state strip underneath (status colours always paired with labels),
// alert markers, a crosshair tooltip and a table view.

const H = 200; // plot height
const STRIP = 10;
const PAD = { l: 34, r: 12, t: 10, b: 44 };
const GAP_S = 20; // gaps longer than this (breaks, pauses) break the line
const GRID = "#e7e7e7";
const AXIS = "#c2c2c2";
const LINE = "#4f46e5";
const STATES: AttentionState[] = ["focused", "decreasing", "low", "distracted", "away"];

const t = (iso: string) => new Date(iso).getTime() / 1000;
const hhmm = (s: number, seconds = false) =>
  new Date(s * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", ...(seconds ? { second: "2-digit" } : {}) });

function useWidth() {
  const [w, setW] = useState(600);
  const ro = useRef<ResizeObserver | null>(null);
  const ref = useCallback((el: HTMLDivElement | null) => {
    ro.current?.disconnect();
    if (el) {
      ro.current = new ResizeObserver(([e]) => setW(Math.max(280, Math.floor(e.contentRect.width))));
      ro.current.observe(el);
    }
  }, []);
  return { ref, w };
}

export function EngagementChart({ buckets, alerts, threshold = 0.5 }: { buckets: BucketView[]; alerts: AlertView[]; threshold?: number }) {
  const { ref, w } = useWidth();
  const [hover, setHover] = useState<number | null>(null);
  const [table, setTable] = useState(false);

  const pts = useMemo(() => buckets.map((b) => ({ ...b, t0: t(b.start), t1: t(b.start) + b.seconds, tm: t(b.start) + b.seconds / 2 })), [buckets]);
  if (pts.length === 0) {
    return (
      <div ref={ref}>
        <p className="py-10 text-center text-sm text-slate-500">No attention data for this session (camera off, or no focus time recorded yet).</p>
      </div>
    );
  }

  const x0 = pts[0].t0;
  const x1 = Math.max(pts[pts.length - 1].t1, x0 + 60);
  const iw = w - PAD.l - PAD.r;
  const X = (s: number) => PAD.l + ((s - x0) / (x1 - x0)) * iw;
  const Y = (v: number) => PAD.t + (1 - v) * H;

  // Line split at gaps.
  let d = "";
  pts.forEach((p, i) => {
    const gap = i === 0 || p.t0 - pts[i - 1].t1 > GAP_S;
    d += `${gap ? "M" : "L"}${X(p.tm).toFixed(1)},${Y(p.avg_score).toFixed(1)}`;
  });

  // State strip: merge consecutive buckets with the same state; 2px surface gap between segments.
  const segs: { s: AttentionState; a: number; b: number }[] = [];
  for (const p of pts) {
    const last = segs[segs.length - 1];
    if (last && last.s === p.state && p.t0 - last.b <= GAP_S) last.b = p.t1;
    else segs.push({ s: p.state, a: p.t0, b: p.t1 });
  }

  const short = x1 - x0 < 600; // under 10 min: label with seconds
  const nTicks = w < 480 ? 3 : 5;
  const ticks = Array.from({ length: nTicks }, (_, i) => x0 + ((x1 - x0) * i) / (nTicks - 1))
    .filter((s, i, all) => i === 0 || hhmm(s, short) !== hhmm(all[i - 1], short));
  const nearest = (s: number) => pts.reduce((best, p, i) => (Math.abs(p.tm - s) < Math.abs(pts[best].tm - s) ? i : best), 0);
  const hp = hover != null ? pts[hover] : null;
  const scoreAt = (s: number) => pts[nearest(s)].avg_score;
  const stripY = PAD.t + H + 8;

  return (
    <div ref={ref}>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-600">
          {STATES.map((s) => (
            <li key={s} className="flex items-center gap-1.5">
              <span className="size-2.5 rounded-sm" style={{ background: ATTENTION_META[s].ring }} />
              {ATTENTION_META[s].label}
            </li>
          ))}
          <li className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-full border-2 border-white bg-amber-500 ring-1 ring-amber-500" />
            Alert
          </li>
        </ul>
        <button onClick={() => setTable((v) => !v)} className="text-xs font-medium text-brand-700 hover:underline">
          {table ? "Show chart" : "Show as table"}
        </button>
      </div>

      {table ? (
        <div className="max-h-72 overflow-y-auto rounded-lg border border-slate-100">
          <table className="w-full text-left text-sm">
            <thead className="sticky top-0 bg-slate-50 text-xs text-slate-500">
              <tr><th className="px-3 py-2 font-medium">Time</th><th className="px-3 py-2 font-medium">Engagement</th><th className="px-3 py-2 font-medium">State</th><th className="px-3 py-2 font-medium">Activity</th></tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {pts.map((p) => (
                <tr key={p.start}>
                  <td className="px-3 py-1.5 tabular-nums text-slate-600">{new Date(p.t0 * 1000).toLocaleTimeString()}</td>
                  <td className="px-3 py-1.5 tabular-nums">{Math.round(p.avg_score * 100)}</td>
                  <td className="px-3 py-1.5">{ATTENTION_META[p.state].label}</td>
                  <td className="px-3 py-1.5 text-slate-600">{ACTIVITY_LABEL[p.activity]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="relative">
          <svg
            width={w}
            height={PAD.t + H + PAD.b}
            className="block select-none"
            role="img"
            aria-label="Engagement score over the session"
            onMouseMove={(e) => {
              const r = e.currentTarget.getBoundingClientRect();
              const s = x0 + ((e.clientX - r.left - PAD.l) / iw) * (x1 - x0);
              setHover(nearest(s));
            }}
            onMouseLeave={() => setHover(null)}
          >
            {[0, 0.25, 0.5, 0.75, 1].map((v) => (
              <g key={v}>
                <line x1={PAD.l} x2={w - PAD.r} y1={Y(v)} y2={Y(v)} stroke={v === 0 ? AXIS : GRID} strokeWidth={1} />
                <text x={PAD.l - 8} y={Y(v)} dy="0.32em" textAnchor="end" className="fill-slate-500 text-[11px] tabular-nums">{v * 100}</text>
              </g>
            ))}
            <line x1={PAD.l} x2={w - PAD.r} y1={Y(threshold)} y2={Y(threshold)} stroke="#94a3b8" strokeWidth={1} />
            <text x={w - PAD.r} y={Y(threshold) - 5} textAnchor="end" className="fill-slate-500 text-[11px]">alert threshold</text>

            <path d={d} fill="none" stroke={LINE} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />

            {segs.map((g, i) => (
              <rect key={i} x={X(g.a) + 1} y={stripY} width={Math.max(1, X(g.b) - X(g.a) - 2)} height={STRIP} rx={2} fill={ATTENTION_META[g.s].ring}>
                <title>{`${ATTENTION_META[g.s].label}: ${hhmm(g.a)}–${hhmm(g.b)}`}</title>
              </rect>
            ))}

            {ticks.map((s, i) => (
              <text key={i} x={X(s)} y={stripY + STRIP + 18} textAnchor={i === 0 ? "start" : i === ticks.length - 1 ? "end" : "middle"} className="fill-slate-500 text-[11px] tabular-nums">
                {hhmm(s, short)}
              </text>
            ))}

            {alerts.map((a) => {
              const s = t(a.created_at);
              if (s < x0 || s > x1) return null;
              return <circle key={a.id} cx={X(s)} cy={Y(scoreAt(s))} r={4.5} fill="#f59e0b" stroke="#fff" strokeWidth={2}><title>{a.message}</title></circle>;
            })}

            {hp && (
              <g pointerEvents="none">
                <line x1={X(hp.tm)} x2={X(hp.tm)} y1={PAD.t} y2={stripY + STRIP} stroke="#64748b" strokeWidth={1} />
                <circle cx={X(hp.tm)} cy={Y(hp.avg_score)} r={4} fill={LINE} stroke="#fff" strokeWidth={2} />
              </g>
            )}
          </svg>
          {hp && (
            <div
              className="pointer-events-none absolute top-0 z-10 w-48 rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-md"
              style={{ left: Math.min(Math.max(0, X(hp.tm) + 12), w - 200) }}
            >
              <p className="font-medium text-slate-900">{new Date(hp.t0 * 1000).toLocaleTimeString()}</p>
              <p className="mt-1 flex justify-between text-slate-600"><span>Engagement</span><span className="font-semibold tabular-nums text-slate-900">{Math.round(hp.avg_score * 100)}</span></p>
              <p className="flex items-center justify-between text-slate-600">
                <span>State</span>
                <span className="flex items-center gap-1.5 text-slate-900"><span className="size-2 rounded-sm" style={{ background: ATTENTION_META[hp.state].ring }} />{ATTENTION_META[hp.state].label}</span>
              </p>
              <p className="flex justify-between text-slate-600"><span>Activity</span><span className="text-slate-900">{ACTIVITY_LABEL[hp.activity]}</span></p>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** One whole (monitored time) split by attention state: a segmented bar with a legend. */
export function StateBreakdown({ parts }: { parts: Record<AttentionState, number> }) {
  const total = STATES.reduce((a, s) => a + (parts[s] ?? 0), 0);
  if (total <= 0) return null;
  return (
    <div>
      <div className="flex h-3 gap-0.5 overflow-hidden rounded-full">
        {STATES.filter((s) => parts[s] > 0).map((s) => (
          <div key={s} style={{ width: `${(parts[s] / total) * 100}%`, background: ATTENTION_META[s].ring }} title={`${ATTENTION_META[s].label}: ${Math.round((parts[s] / total) * 100)}%`} />
        ))}
      </div>
      <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-600">
        {STATES.filter((s) => parts[s] > 0).map((s) => (
          <li key={s} className="flex items-center gap-1.5">
            <span className="size-2.5 rounded-sm" style={{ background: ATTENTION_META[s].ring }} />
            {ATTENTION_META[s].label} <span className="tabular-nums text-slate-900">{Math.round((parts[s] / total) * 100)}%</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
