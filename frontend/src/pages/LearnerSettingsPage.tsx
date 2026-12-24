import { useEffect, useState } from "react";
import { Navigate } from "react-router";

import { ApiError, getMe } from "../api/client";
import type { CurrentUser } from "../api/client";
import { KeyboardShortcutsSection } from "../components/KeyboardShortcutsSection";
import { NotificationPreferencesSection } from "../components/NotificationPreferencesSection";
import { PasswordChangeForm } from "../components/PasswordChangeForm";
import { LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";

/** Learner settings: notification toggles and password change. */
export function LearnerSettingsPage() {
  usePageTitle("Settings");
  const [me, setMe] = useState<CurrentUser | null>(null);
  const [checked, setChecked] = useState(false);

  useEffect(() => {
    let cancelled = false;
    getMe()
      .then((user) => {
        if (!cancelled) setMe(user);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        // /auth/me/ is exempt from the client's unauthenticated redirect
        // (it is the session probe), so send expired sessions to log in
        // through the same event the shell listens for.
        if (err instanceof ApiError && err.status === 401) {
          window.dispatchEvent(new CustomEvent("cornmark:unauthenticated"));
        }
        // Other probe failures fail open: the form still renders and its
        // own submit reports API errors.
      })
      .finally(() => {
        if (!cancelled) setChecked(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!checked) {
    return <LoadingState label="Loading settings…" />;
  }
  if (me !== null && !me.is_learner) {
    // Staff belong on the full settings page; symmetric with the learner
    // redirect in SettingsPage. A failed probe leaves `me` null and fails
    // open to the form rather than bouncing a learner to staff settings.
    return <Navigate to="/settings" replace />;
  }
  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-bold">Settings</h1>
      <NotificationPreferencesSection />
      <KeyboardShortcutsSection />
      <PasswordChangeForm />
    </div>
  );
}
