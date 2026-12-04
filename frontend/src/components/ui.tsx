import type { ButtonHTMLAttributes, ReactNode } from "react";
import type { Activity, AttentionState, ModuleState } from "../api/types";

export function Card({ title, action, children, className = "" }: {
  title?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`rounded-2xl border border-slate-200 bg-white p-5 shadow-sm ${className}`}>
      {(title || action) && (
        <header className="mb-4 flex items-center justify-between gap-3">
          {title && <h2 className="text-sm font-semibold text-slate-500">{title}</h2>}
          {action}
        </header>
      )}
      {children}
    </section>
  );
}

const MODULE_STYLE: Record<ModuleState, { dot: string; text: string; label: string }> = {
  ok: { dot: "bg-emerald-500", text: "text-emerald-700 bg-emerald-50", label: "Online" },
  degraded: { dot: "bg-amber-500", text: "text-amber-700 bg-amber-50", label: "Degraded" },
  offline: { dot: "bg-rose-500", text: "text-rose-700 bg-rose-50", label: "Offline" },
  error: { dot: "bg-rose-500", text: "text-rose-700 bg-rose-50", label: "Error" },
  disabled: { dot: "bg-slate-400", text: "text-slate-600 bg-slate-100", label: "Disabled" },
  planned: { dot: "bg-slate-300", text: "text-slate-500 bg-slate-100", label: "Planned" },
};

export function StatusPill({ state, label }: { state: ModuleState; label?: string }) {
  const s = MODULE_STYLE[state];
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ${s.text}`}>
      <span className={`size-1.5 rounded-full ${s.dot}`} />
      {label ?? s.label}
    </span>
  );
}

export const ATTENTION_META: Record<AttentionState, { label: string; color: string; bar: string; ring: string }> = {
  focused: { label: "Focused", color: "text-emerald-700 bg-emerald-50", bar: "bg-emerald-500", ring: "#10b981" },
  decreasing: { label: "Attention decreasing", color: "text-amber-700 bg-amber-50", bar: "bg-amber-500", ring: "#f59e0b" },
  low: { label: "Low attention", color: "text-rose-700 bg-rose-50", bar: "bg-rose-500", ring: "#f43f5e" },
  distracted: { label: "Distracted", color: "text-fuchsia-700 bg-fuchsia-50", bar: "bg-fuchsia-500", ring: "#d946ef" },
  away: { label: "Away", color: "text-slate-600 bg-slate-100", bar: "bg-slate-400", ring: "#94a3b8" },
  unknown: { label: "No data", color: "text-slate-500 bg-slate-100", bar: "bg-slate-300", ring: "#cbd5e1" },
};

export function ScoreRing({ value, state }: { value: number | null; state: AttentionState }) {
  const r = 52;
  const c = 2 * Math.PI * r;
  const pct = value == null ? 0 : Math.max(0, Math.min(1, value));
  return (
    <div className="relative size-36 shrink-0">
      <svg viewBox="0 0 120 120" className="size-full -rotate-90">
        <circle cx="60" cy="60" r={r} fill="none" stroke="#e2e8f0" strokeWidth="10" />
        <circle
          cx="60"
          cy="60"
          r={r}
          fill="none"
          stroke={ATTENTION_META[state].ring}
          strokeWidth="10"
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={c * (1 - pct)}
          style={{ transition: "stroke-dashoffset 0.6s ease, stroke 0.6s ease" }}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="text-3xl font-semibold tabular-nums text-slate-900">
          {value == null ? "–" : Math.round(pct * 100)}
        </span>
        <span className="text-xs text-slate-500">engagement</span>
      </div>
    </div>
  );
}

export function Meter({ label, value }: { label: string; value: number | null }) {
  return (
    <div>
      <div className="mb-1 flex justify-between text-xs text-slate-500">
        <span>{label}</span>
        <span className="tabular-nums">{value == null ? "–" : `${Math.round(value * 100)}%`}</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-slate-100">
        <div
          className="h-full rounded-full bg-brand-500 transition-all duration-500"
          style={{ width: `${value == null ? 0 : Math.round(value * 100)}%` }}
        />
      </div>
    </div>
  );
}

export function Button({ children, variant = "primary", ...props }: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary";
}) {
  const styles =
    variant === "primary"
      ? "bg-brand-600 text-white hover:bg-brand-700 disabled:bg-brand-600/50"
      : "border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 disabled:text-slate-400";
  return (
    <button
      {...props}
      className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-sm font-medium transition disabled:cursor-not-allowed ${styles} ${props.className ?? ""}`}
    >
      {children}
    </button>
  );
}

export const ACTIVITY_LABEL: Record<Activity, string> = {
  screen: "Looking at the screen",
  notes: "Reading / writing notes",
  looking_away: "Looking away",
  phone: "Phone in view",
  eyes_closed: "Eyes closed",
  absent: "Not at the desk",
  unknown: "–",
};
