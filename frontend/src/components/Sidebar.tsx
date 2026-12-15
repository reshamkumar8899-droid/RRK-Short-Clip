import { NavLink, Link } from "react-router-dom";
import { LogOut, Scissors, Globe } from "lucide-react";
import { useStore } from "../store/useStore";
import { BRAND } from "../brand";
import { NAV } from "../nav";

export default function Sidebar() {
  const logout = useStore((s) => s.logout);

  return (
    <aside className="hidden md:flex w-20 lg:w-64 bg-paper2 border-r border-rule flex-col h-screen sticky top-0 shrink-0">
      <Link to="/" className="p-6 flex items-center gap-3" title="RRK home">
        <div className="w-8 h-8 bg-paper3 rounded-input border border-rule flex items-center justify-center shrink-0">
          <Scissors size={16} className="text-brass" />
        </div>
        <span className="font-display lowercase text-lg text-ink hidden lg:block truncate">
          {BRAND.name}
        </span>
      </Link>

      <nav className="flex-1 px-2 lg:px-4 py-2 space-y-1">
        {NAV.map(({ to, icon: Icon, label, ord }) => (
          <NavLink
            key={to}
            to={to}
            end={to === "/dashboard"}
            title={label}
            className={({ isActive }) =>
              `relative w-full flex items-center gap-3 px-3 py-2.5 rounded-input transition-colors ${
                isActive
                  ? "bg-paper3 text-ink"
                  : "text-muted hover:text-ink2 hover:bg-paper3/50"
              }`
            }
          >
            {({ isActive }) => (
              <>
                {isActive && (
                  <span
                    className="absolute left-0 top-1.5 bottom-1.5 w-0.5 bg-brass rounded-full"
                    aria-hidden="true"
                  />
                )}
                <Icon size={18} className={`shrink-0 ${isActive ? "text-brass" : ""}`} />
                <span className="text-sm lowercase hidden lg:block flex-1 text-left truncate">
                  {label}
                </span>
                <span className="readout hidden lg:block">{ord}</span>
              </>
            )}
          </NavLink>
        ))}
      </nav>

      <div className="p-2 lg:p-4 border-t border-rule space-y-1">
        <Link
          to="/"
          className="flex items-center gap-2 px-3 py-2 text-xs lowercase text-muted hover:text-ink2 transition-colors"
        >
          <Globe size={14} className="shrink-0" />
          <span className="hidden lg:block truncate">landing page</span>
        </Link>
        <button
          onClick={logout}
          className="flex w-full items-center gap-2 px-3 py-2 text-xs lowercase text-muted hover:text-danger transition-colors"
        >
          <LogOut size={14} className="shrink-0" />
          <span className="hidden lg:block truncate">logout</span>
        </button>
      </div>
    </aside>
  );
}
