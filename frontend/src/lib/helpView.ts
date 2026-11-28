import { useCallback, useEffect, useState } from "react";

import { getMe, listAllCourses } from "../api/client";
import { HELP_ROLES, type HelpView } from "./help";

/**
 * Help-view selection: which role's article set the help center shows.
 *
 * The choice persists in a cookie so it works identically for logged-out
 * visitors and signed-in users. When no cookie exists, the default is the
 * signed-in user's role — `is_learner` maps to `student`; staff map to
 * `instructor` when they hold an instructor membership (or have no course
 * memberships at all, e.g. a superadmin) and `ta` otherwise. Anonymous
 * visitors default to `all`, which browses every role's set.
 */

const COOKIE_NAME = "cornmark_help_role";
const COOKIE_MAX_AGE = 60 * 60 * 24 * 365;

export function getHelpViewCookie(): HelpView | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie.match(
    new RegExp(`(?:^|;\\s*)${COOKIE_NAME}=(all|${HELP_ROLES.join("|")})(?=;|$)`),
  );
  return (match?.[1] as HelpView | undefined) ?? null;
}

export function setHelpViewCookie(view: HelpView): void {
  if (typeof document === "undefined") return;
  const secure = window.location.protocol === "https:" ? "; secure" : "";
  document.cookie = `${COOKIE_NAME}=${view}; path=/; max-age=${COOKIE_MAX_AGE}; samesite=lax${secure}`;
}

async function detectHelpRole(): Promise<HelpView> {
  try {
    const me = await getMe();
    if (me.is_learner) return "student";
    const courses = await listAllCourses();
    const roles = new Set(courses.map((c) => c.role));
    if (roles.has("instructor") || roles.size === 0) return "instructor";
    if (roles.has("ta")) return "ta";
    return "instructor";
  } catch {
    // Logged out or the profile lookup failed — show every set.
    return "all";
  }
}

export interface HelpViewState {
  view: HelpView;
  /** False until the default view is resolved (cookie or profile). */
  ready: boolean;
  /** Persist `view` to the cookie and update state. */
  setView: (view: HelpView) => void;
}

export function useHelpView(preselected?: HelpView | null): HelpViewState {
  // A `?role=` deep link already determines the view — skip profile
  // detection entirely and let the caller persist it via `setView`.
  const [view, setViewState] = useState<HelpView | null>(
    () => getHelpViewCookie() ?? preselected ?? null,
  );
  const [ready, setReady] = useState(() => view !== null);

  useEffect(() => {
    if (view !== null) return;
    let cancelled = false;
    detectHelpRole().then((detected) => {
      if (cancelled) return;
      setViewState(detected);
      setReady(true);
    });
    return () => {
      cancelled = true;
    };
  }, [view]);

  const setView = useCallback((next: HelpView) => {
    setHelpViewCookie(next);
    setViewState(next);
    setReady(true);
  }, []);

  return { view: view ?? "all", ready, setView };
}
