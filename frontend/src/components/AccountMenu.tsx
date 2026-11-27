import { useEffect, useState } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router";

import { ApiError, getMe, logout } from "../api/client";
import type { CurrentUser } from "../api/client";

/**
 * Shows the signed-in user with a logout control, or a log-in link when the
 * session is absent/expired (401 from /api/v1/auth/me/).
 */
export function AccountMenu() {
  const navigate = useNavigate();
  const location = useLocation();
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [checked, setChecked] = useState(false);

  // AppShell stays mounted across route changes, so refetch on navigation:
  // a successful login (or an expired session) must update the menu without
  // a full reload.
  useEffect(() => {
    let cancelled = false;
    getMe()
      .then((me) => {
        if (!cancelled) setUser(me);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) {
          // Session expired or was revoked — drop the stale user.
          setUser(null);
        }
        // Transient failures keep the current state rather than
        // fabricating a session change.
      })
      .finally(() => {
        if (!cancelled) setChecked(true);
      });
    return () => {
      cancelled = true;
    };
  }, [location.key]);

  async function onLogout() {
    try {
      await logout();
    } finally {
      setUser(null);
      navigate("/login", { replace: true });
    }
  }

  if (!checked) {
    return null;
  }
  if (!user) {
    return (
      <div className="flex items-center gap-1">
        <Link to="/login" className="rounded px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100">
          Log in
        </Link>
        <HelpNavLink />
      </div>
    );
  }
  const displayName = [user.first_name, user.last_name].filter(Boolean).join(" ") || user.email;
  return (
    <div className="flex items-center gap-3">
      <span className="text-sm text-slate-600" title={user.email}>
        {displayName}
      </span>
      {!user.is_learner ? <SettingsNavLink /> : null}
      <HelpNavLink />
      <button
        type="button"
        onClick={onLogout}
        className="rounded px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
      >
        Log out
      </button>
    </div>
  );
}

function SettingsNavLink() {
  return (
    <NavLink
      to="/settings"
      className={({ isActive }) =>
        `rounded px-3 py-2 text-sm font-medium ${
          isActive ? "bg-slate-100 text-slate-900" : "text-slate-700 hover:bg-slate-100"
        }`
      }
    >
      Settings
    </NavLink>
  );
}

function HelpNavLink() {
  return (
    <NavLink
      to="/help"
      className={({ isActive }) =>
        `rounded px-3 py-2 text-sm font-medium ${
          isActive ? "bg-slate-100 text-slate-900" : "text-slate-700 hover:bg-slate-100"
        }`
      }
    >
      Help
    </NavLink>
  );
}
