import { useState } from "react";
import { Outlet, Navigate, Link, useLocation } from "react-router-dom";
import { Menu, Plus, X } from "lucide-react";
import Sidebar from "../components/Sidebar";
import { NAV } from "../nav";
import { useStore } from "../store/useStore";
import { BRAND } from "../brand";

export default function DashboardLayout() {
  const token = useStore((s) => s.token);
  const [navOpen, setNavOpen] = useState(false);
  const location = useLocation();

  if (!token) return <Navigate to="/login" replace />;

  const active = NAV.find((n) =>
    n.to === "/dashboard" ? location.pathname === "/dashboard" : location.pathname.startsWith(n.to)
  );

  return (
    <div className="flex min-h-screen bg-paper text-ink2">
      <Sidebar />

      {navOpen && (
        <div className="md:hidden fixed inset-0 z-50 flex" role="dialog" aria-modal="true">
          <div className="absolute inset-0 bg-black/70" onClick={() => setNavOpen(false)} aria-hidden="true" />
          <div className="relative w-[17rem] max-w-[82vw] h-full bg-paper2 border-r border-rule flex flex-col">
            <div className="flex items-center justify-between px-5 h-14 border-b border-rule">
              <Link to="/" className="flex items-center gap-2.5">
                <span className="grid h-7 w-7 place-items-center rounded-input bg-paper3 border border-rule">
                  <span className="text-brass text-sm">✂</span>
                </span>
                <span className="font-display lowercase text-lg text-ink">{BRAND.name}</span>
              </Link>
              <button onClick={() => setNavOpen(false)} aria-label="close navigation" className="p-2 -mr-2 text-muted">
                <X size={18} />
              </button>
            </div>
            <nav className="flex-1 overflow-y-auto px-3 py-3 space-y-1">
              {NAV.map(({ to, icon: Icon, label, ord }) => {
                const isActive = to === "/dashboard" ? location.pathname === "/dashboard" : location.pathname.startsWith(to);
                return (
                  <Link
                    key={to}
                    to={to}
                    onClick={() => setNavOpen(false)}
                    className={`relative flex items-center gap-3 px-3 py-3 rounded-input transition-colors ${
                      isActive ? "bg-paper3 text-ink" : "text-muted"
                    }`}
                  >
                    {isActive && <span className="absolute left-0 top-2 bottom-2 w-0.5 bg-brass rounded-full" />}
                    <Icon size={18} className={isActive ? "text-brass" : ""} />
                    <span className="text-[0.95rem] lowercase flex-1 text-left truncate">{label}</span>
                    <span className="readout">{ord}</span>
                  </Link>
                );
              })}
            </nav>
          </div>
        </div>
      )}

      <main className="flex-1 min-w-0 flex flex-col min-h-screen">
        <header className="h-14 border-b border-rule bg-paper flex items-center justify-between gap-2 px-3 sm:px-6 sticky top-0 z-10">
          <div className="flex items-center gap-2 sm:gap-4 min-w-0">
            <button onClick={() => setNavOpen(true)} aria-label="open navigation" className="md:hidden -ml-1 p-2 rounded-input text-muted">
              <Menu size={20} />
            </button>
            <span className="md:hidden font-display lowercase text-base text-ink truncate">
              {active?.label || BRAND.name}
            </span>
            <span className="hidden md:block readout">workspace / {active?.label || "dashboard"}</span>
          </div>
          <div className="flex items-center gap-2 sm:gap-3 shrink-0">
            <Link to="/studio" className="btn-quiet px-3 py-1.5 text-xs">
              <Plus size={14} />
              <span className="hidden sm:inline">new clip job</span>
            </Link>
            <span className="badge-brass hidden sm:inline-flex">signed in</span>
          </div>
        </header>

        <div className="p-6 md:p-10 pb-24 md:pb-10 max-w-6xl w-full">
          <Outlet />
        </div>
      </main>

      <nav className="md:hidden fixed bottom-0 inset-x-0 z-40 border-t border-rule bg-paper2">
        <div className="flex items-stretch">
          {NAV.map(({ to, icon: Icon, label }) => {
            const isActive = to === "/dashboard" ? location.pathname === "/dashboard" : location.pathname.startsWith(to);
            return (
              <Link
                key={to}
                to={to}
                className={`flex-1 min-w-0 flex flex-col items-center justify-center gap-1 py-2 min-h-[56px] ${
                  isActive ? "text-ink" : "text-muted"
                }`}
              >
                <Icon size={19} className={isActive ? "text-brass" : ""} />
                <span className="text-[10.5px] lowercase leading-none truncate max-w-full px-0.5">
                  {label.split(" ").slice(-1)}
                </span>
              </Link>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
