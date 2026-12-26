import { useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router";

import { getAppConfig } from "../api/client";
import logoUrl from "../assets/logo.svg";
import { AccountMenu } from "./AccountMenu";
import { CourseContextChip } from "./CourseContextChip";
import { CourseNav } from "./CourseNav";
import { NewTabLink } from "./NewTabLink";
import { useOnlineStatus } from "../lib/useOnlineStatus";

export function AppShell() {
  const location = useLocation();
  const navigate = useNavigate();
  const mainRef = useRef<HTMLElement>(null);
  const previousPathname = useRef(location.pathname);
  const online = useOnlineStatus();
  // LTI tool pages (e.g. the deep-link picker) run inside the platform's
  // iframe with a signed state token, not a session — there is no account
  // menu to show, and a "Log in" link would be misleading.
  const isLtiToolPage = location.pathname.startsWith("/lti/");
  // Software version stamp (ADR 0134), reported by the backend config
  // endpoint so the SPA and API can never disagree. Hidden on failure —
  // the version is diagnostic, never essential content.
  const [version, setVersion] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getAppConfig()
      .then((config) => {
        if (!cancelled) setVersion(config.version);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  // Any API call that hits a 401 means the session is gone; send the
  // user to log in and return them here afterwards.
  useEffect(() => {
    const onUnauthenticated = () => {
      if (location.pathname === "/login" || isLtiToolPage) return;
      navigate("/login", {
        replace: true,
        state: {
          from: `${location.pathname}${location.search}`,
          sessionExpired: true,
        },
      });
    };
    window.addEventListener("cornmark:unauthenticated", onUnauthenticated);
    return () =>
      window.removeEventListener("cornmark:unauthenticated", onUnauthenticated);
  }, [navigate, location.pathname, location.search, isLtiToolPage]);

  // Pathname navigations otherwise leave focus on the old control and keep
  // the previous scroll offset. Moving focus to the main landmark lands
  // keyboard/screen-reader users at the start of the new page and restores
  // the top-of-content scroll position. Search-parameter-only updates are
  // not new pages: controls such as table filters, question navigation, and
  // pagination remain responsible for their own focus preservation. The
  // initial location is exempt: autofocusing <main> on load would move
  // focus past the skip link, making it unreachable by keyboard.
  useEffect(() => {
    if (previousPathname.current === location.pathname) return;
    previousPathname.current = location.pathname;
    mainRef.current?.focus();
  }, [location.pathname]);

  return (
    <div className="flex min-h-screen flex-col bg-slate-50 text-slate-900">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:absolute focus:left-4 focus:top-4 focus:z-10 focus:rounded focus:bg-white focus:px-4 focus:py-2 focus:shadow"
      >
        Skip to main content
      </a>
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-1 px-4 py-3">
          <NavLink
            to="/"
            end
            className="flex items-center gap-2 text-lg font-semibold text-slate-900 hover:text-slate-600"
          >
            <img src={logoUrl} alt="" className="h-8 w-auto" />
            CornMark
          </NavLink>
          <CourseContextChip />
          {!isLtiToolPage && (
            <div className="ml-auto">
              <AccountMenu />
            </div>
          )}
        </div>
      </header>
      {!online && (
        <div
          role="status"
          className="border-b border-amber-300 bg-amber-50 px-4 py-2 text-center text-sm font-medium text-amber-900"
        >
          You are offline — page data may be stale and changes can&apos;t be
          saved until the connection returns.
        </div>
      )}
      <main
        id="main-content"
        ref={mainRef}
        tabIndex={-1}
        className="mx-auto w-full max-w-6xl flex-1 px-4 pb-8 pt-6 focus:outline-none"
      >
        <CourseNav />
        <Outlet />
      </main>
      <footer className="border-t border-slate-200 bg-white px-4 py-4 text-center text-sm text-slate-600">
        CornMark — exam &amp; code project grading ·{" "}
        <NewTabLink
          href="https://github.com/psybers/cornmark"
          className="underline hover:text-slate-700"
        >
          GitHub
        </NewTabLink>
        {version && <> · Version {version}</>}
      </footer>
    </div>
  );
}
