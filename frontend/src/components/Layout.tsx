import { NavLink, Outlet } from "react-router";
import { useHealth, useVision } from "../api/client";
import { Toasts } from "../api/live";
import { fmtClock, PHASE_META, useCurrentSession } from "./session";

const NAV = [
  { to: "/", label: "Dashboard", icon: "M3 12l9-8 9 8M5 10v10h5v-6h4v6h5V10" },
  { to: "/study", label: "Study Assistant", icon: "M4 5a2 2 0 012-2h9l5 5v11a2 2 0 01-2 2H6a2 2 0 01-2-2zM14 3v5h5M8 13h8M8 17h5" },
  { to: "/quiz", label: "Quiz", icon: "M9 6h11M9 12h11M9 18h11M4 6l1 1 2-2M4 12l1 1 2-2M4 18l1 1 2-2" },
  { to: "/attention", label: "Attention", icon: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zm10 3a3 3 0 100-6 3 3 0 000 6z" },
  { to: "/productivity", label: "Productivity", icon: "M12 7v5l3 2M21 12a9 9 0 11-18 0 9 9 0 0118 0z" },
  { to: "/settings", label: "Settings", icon: "M4 6h16M4 12h16M4 18h16M8 4v4M16 10v4M10 16v4" },
];

function Icon({ d }: { d: string }) {
  return (
    <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d={d} />
    </svg>
  );
}

export default function Layout() {
  const health = useHealth();
  const vision = useVision();
  const monitoring = vision.data?.status?.monitor === "running";
  const simulated = vision.data?.health?.source === "mock";
  const session = useCurrentSession().data;

  return (
    <div className="flex h-full">
      <aside className="hidden w-60 shrink-0 flex-col border-r border-slate-200 bg-white px-4 py-6 md:flex">
        <div className="mb-8 flex items-center gap-2.5 px-2">
          <img src="/favicon.svg" alt="" className="size-8" />
          <span className="text-lg font-semibold tracking-tight text-slate-900">Cognibud</span>
        </div>
        <nav className="flex flex-col gap-1">
          {NAV.map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              end={n.to === "/"}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition ${
                  isActive ? "bg-brand-50 text-brand-700" : "text-slate-600 hover:bg-slate-50 hover:text-slate-900"
                }`
              }
            >
              <Icon d={n.icon} />
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="mt-auto space-y-2 px-2 text-xs text-slate-500">
          {session && (
            <NavLink to="/productivity" className="block rounded-lg border border-slate-200 px-3 py-2 hover:bg-slate-50">
              <span className={`font-semibold ${PHASE_META[session.phase].text}`}>{PHASE_META[session.phase].label}</span>
              <span className="float-right font-semibold tabular-nums text-slate-900">{fmtClock(session.phase_remaining)}</span>
              <span className="block text-slate-500">{session.waiting ? "waiting for you" : session.paused ? "paused" : `Pomodoro ${session.pomodoro_number}`}</span>
            </NavLink>
          )}
          {/* Privacy requirement: monitoring must always be clearly visible. */}
          <div className={`flex items-center gap-2 rounded-lg px-3 py-2 ${monitoring ? "bg-rose-50 text-rose-700" : "bg-slate-50"}`}>
            <span className={`size-2 rounded-full ${monitoring ? "animate-pulse bg-rose-500" : "bg-slate-300"}`} />
            {monitoring ? (simulated ? "Monitoring (simulated)" : "Camera monitoring ON") : "Camera monitoring off"}
          </div>
          <p className="px-1">Backend {health.isSuccess ? `v${health.data.version}` : "offline"}</p>
        </div>
      </aside>

      <main className="flex-1 overflow-y-auto">
        {health.isError && (
          <div className="border-b border-rose-200 bg-rose-50 px-8 py-2.5 text-sm text-rose-700">
            Can't reach the Cognibud backend. Is it running on port 8000?
          </div>
        )}
        <div className="mx-auto max-w-6xl px-5 py-8 md:px-8">
          <Outlet />
        </div>
      </main>
      <Toasts />
    </div>
  );
}
