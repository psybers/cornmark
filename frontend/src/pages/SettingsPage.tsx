import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Navigate } from "react-router";

import {
  ApiError,
  authorizeConnection,
  createConnection,
  deleteConnection,
  getAppConfig,
  getConnectionJob,
  getMe,
  listConnectionJobs,
  listConnections,
  syncConnectionMetadata,
  updateConnection,
  updateMe,
  type AppConfig,
  type Connection,
  type CurrentUser,
  type Job,
} from "../api/client";
import { HelpLink } from "../components/HelpLink";
import { NotificationPreferencesSection } from "../components/NotificationPreferencesSection";
import { PasswordChangeForm } from "../components/PasswordChangeForm";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";

const ACTIVE_STATUSES = new Set(["pending", "running"]);

function isActive(job: Job): boolean {
  return ACTIVE_STATUSES.has(job.status);
}

function errorDetail(err: unknown): string {
  if (err instanceof ApiError) {
    const fieldMessages = Object.values(err.fieldErrors ?? {})
      .flat()
      .join(" ");
    return fieldMessages || err.message;
  }
  return err instanceof Error ? err.message : "Something went wrong.";
}

const STATUS_CLASS: Record<Connection["status"], string> = {
  active: "text-emerald-700",
  pending: "text-amber-700",
  revoked: "text-red-700",
  error: "text-amber-700",
};

type LmsProviderInfo = AppConfig["lms_providers"][number];

function providerLabel(spec: LmsProviderInfo | undefined, key: string): string {
  const name = spec?.name ?? key;
  return name.charAt(0).toUpperCase() + name.slice(1);
}

export function SettingsPage() {
  usePageTitle("Settings");
  const [connections, setConnections] = useState<Connection[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [connJobs, setConnJobs] = useState<Record<string, Job>>({});
  const [jobErrors, setJobErrors] = useState<
    Record<string, { jobId: string; errors: string[] }>
  >({});
  const fetchedJobDetails = useRef<Set<string>>(new Set());

  // Provider choices come from the backend registry (/api/v1/config/) so
  // new LMS providers appear without a frontend change.
  const [appConfig, setAppConfig] = useState<AppConfig | null>(null);
  const [provider, setProvider] = useState<string | null>(null);
  const [baseUrl, setBaseUrl] = useState("");
  const [token, setToken] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [syncing, setSyncing] = useState<string | null>(null);
  const [reconnectId, setReconnectId] = useState<string | null>(null);
  const [reconnectToken, setReconnectToken] = useState("");
  const [reconnectBaseUrl, setReconnectBaseUrl] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  // Learner accounts never see LMS connection settings (instructors own
  // LMS sync); fail open on probe errors since this is UX, not authz.
  const [me, setMe] = useState<CurrentUser | null>(null);
  const [meFailed, setMeFailed] = useState(false);
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [profileSaving, setProfileSaving] = useState(false);
  const [profileError, setProfileError] = useState<string | null>(null);
  const [profileSaved, setProfileSaved] = useState(false);
  // One-shot banner for the OAuth redirect-back (?lms_oauth_connected /
  // ?lms_oauth_error set by the backend callback view). Read once at
  // mount; the effect below scrubs the query string so refreshes don't
  // repeat the banner.
  const [oauthNotice] = useState<string | null>(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("lms_oauth_connected")) return "LMS authorization completed.";
    if (params.get("lms_oauth_error")) {
      return "LMS authorization failed or was cancelled — try connecting again.";
    }
    return null;
  });

  useEffect(() => {
    let cancelled = false;
    getAppConfig()
      .then((config) => {
        if (!cancelled) setAppConfig(config);
      })
      .catch(() => {
        // Provider list is UX only; the form still works with the
        // server-side validation as the authority.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const providers = (appConfig?.lms_providers ?? []).filter(
    (p) => !appConfig?.demo_mode || p.demo_allowed,
  );
  const selectedProvider = provider ?? providers[0]?.key ?? "";
  const providerSpec = providers.find((p) => p.key === selectedProvider);
  const needsToken = providerSpec?.credential === "token";
  const needsOAuth = providerSpec?.credential === "oauth2";
  const specFor = (key: string) => providers.find((p) => p.key === key);

  // Scrub the OAuth redirect-back flags from the URL after mount.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (!params.get("lms_oauth_connected") && !params.get("lms_oauth_error")) return;
    window.history.replaceState(null, "", window.location.pathname);
  }, []);

  useEffect(() => {
    let cancelled = false;
    getMe()
      .then((user) => {
        if (cancelled) return;
        setMe(user);
        setFirstName(user.first_name);
        setLastName(user.last_name);
      })
      .catch(() => {
        if (!cancelled) setMeFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const refreshJobs = useCallback(async (conns: Connection[]) => {
    const entries = await Promise.all(
      conns.map(async (conn) => {
        try {
          const res = await listConnectionJobs(conn.id);
          // results are newest-first; keep the latest job so finished
          // failures stay visible until the next sync.
          return [conn.id, res.results[0]] as const;
        } catch {
          return [conn.id, undefined] as const;
        }
      }),
    );
    const next: Record<string, Job> = {};
    for (const [id, job] of entries) {
      if (job) next[id] = job;
    }
    setConnJobs(next);
  }, []);

  const load = useCallback(async () => {
    try {
      const res = await listConnections();
      setConnections(res.results);
      setLoadError(null);
      void refreshJobs(res.results);
    } catch (err) {
      setLoadError(errorDetail(err));
    }
  }, [refreshJobs]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  useEffect(() => {
    if (!Object.values(connJobs).some(isActive)) return;
    const timer = setInterval(() => {
      setConnections((current) => {
        if (current) void refreshJobs(current);
        return current;
      });
    }, 3000);
    return () => clearInterval(timer);
  }, [connJobs, refreshJobs]);

  // Fetch job detail once per terminal job to surface per-item errors.
  useEffect(() => {
    const pending = Object.entries(connJobs).filter(
      ([connId, job]) =>
        !isActive(job) &&
        !fetchedJobDetails.current.has(`${connId}/${job.id}`),
    );
    if (pending.length === 0) return;
    for (const [connId, job] of pending) {
      fetchedJobDetails.current.add(`${connId}/${job.id}`);
      getConnectionJob(connId, job.id)
        .then((detail) => {
          const errors = detail.items
            .map((item) => item.error)
            .filter((error): error is string => Boolean(error));
          if (errors.length > 0) {
            setJobErrors((current) => ({
              ...current,
              [connId]: { jobId: job.id, errors },
            }));
          }
        })
        .catch(() => {
          fetchedJobDetails.current.delete(`${connId}/${job.id}`);
        });
    }
  }, [connJobs]);

  async function handleCreate(event: FormEvent) {
    event.preventDefault();
    setFormError(null);
    if (needsToken && !token.trim()) {
      setFormError(`A ${providerSpec?.name ?? "provider"} API token is required.`);
      return;
    }
    setSaving(true);
    try {
      const conn = await createConnection({
        provider: selectedProvider,
        base_url:
          baseUrl.trim() || providerSpec?.default_base_url || "",
        ...(needsToken && token.trim() ? { token: token.trim() } : {}),
      });
      setToken("");
      setBaseUrl("");
      if (needsOAuth) {
        // OAuth providers finish via a browser redirect to the
        // provider's authorize page; the callback returns here.
        const { authorization_url } = await authorizeConnection(conn.id);
        window.location.assign(authorization_url);
        return;
      }
      await load();
    } catch (err) {
      setFormError(errorDetail(err));
    } finally {
      setSaving(false);
    }
  }

  async function startOAuth(conn: Connection) {
    setActionError(null);
    try {
      const { authorization_url } = await authorizeConnection(conn.id);
      window.location.assign(authorization_url);
    } catch (err) {
      setActionError(errorDetail(err));
    }
  }

  async function handleSync(conn: Connection) {
    setSyncing(conn.id);
    setActionError(null);
    try {
      await syncConnectionMetadata(conn.id);
      if (connections) void refreshJobs(connections);
    } catch (err) {
      setActionError(errorDetail(err));
    } finally {
      setSyncing(null);
    }
  }

  async function handleReconnect(conn: Connection) {
    setActionError(null);
    if (specFor(conn.provider)?.credential === "oauth2") {
      // OAuth connections re-authorize in the browser rather than
      // accepting pasted credentials.
      void startOAuth(conn);
      return;
    }
    try {
      await updateConnection(conn.id, {
        ...(reconnectToken.trim() ? { token: reconnectToken.trim() } : {}),
        ...(reconnectBaseUrl.trim() ? { base_url: reconnectBaseUrl.trim() } : {}),
      });
      setReconnectId(null);
      setReconnectToken("");
      setReconnectBaseUrl("");
      await load();
    } catch (err) {
      setActionError(errorDetail(err));
    }
  }

  async function handleDelete(conn: Connection) {
    setActionError(null);
    try {
      await deleteConnection(conn.id);
      setConfirmDeleteId(null);
      await load();
    } catch (err) {
      setActionError(errorDetail(err));
    }
  }

  async function handleSaveProfile(event: FormEvent) {
    event.preventDefault();
    setProfileError(null);
    setProfileSaved(false);
    setProfileSaving(true);
    try {
      const updated = await updateMe({
        first_name: firstName.trim(),
        last_name: lastName.trim(),
      });
      setMe(updated);
      setProfileSaved(true);
    } catch (err) {
      setProfileError(errorDetail(err));
    } finally {
      setProfileSaving(false);
    }
  }

  if (me === null && !meFailed) {
    return <LoadingState label="Loading settings" />;
  }
  if (me?.is_learner) {
    // Learners get a password-only settings page; LMS connections and the
    // profile editor are staff surfaces.
    return <Navigate to="/learner/settings" replace />;
  }
  if (loadError) {
    return <ErrorState title="Could not load settings" detail={loadError} onRetry={() => void load()} />;
  }
  if (connections === null) {
    return <LoadingState label="Loading settings" />;
  }

  return (
    <div className="space-y-8">
      {me ? (
        <section aria-labelledby="profile-heading" className="space-y-4">
          <div className="flex items-center gap-2">
            <h1 id="profile-heading" className="text-2xl font-bold">
              Your profile
            </h1>
            <HelpLink slug="account-settings" />
          </div>
          <p className="text-slate-600">
            This name is how you appear to students and staff. Your sign-in
            email ({me.email}) cannot be changed here.
          </p>
          <form
            className="flex max-w-2xl flex-wrap items-end gap-3"
            onSubmit={(event) => void handleSaveProfile(event)}
          >
            <label className="grow text-sm">
              <span className="mb-1 block text-slate-600">First name</span>
              <input
                type="text"
                autoComplete="given-name"
                value={firstName}
                onChange={(e) => {
                  setFirstName(e.target.value);
                  setProfileSaved(false);
                }}
                className="w-full rounded border border-slate-300 px-3 py-2"
              />
            </label>
            <label className="grow text-sm">
              <span className="mb-1 block text-slate-600">Last name</span>
              <input
                type="text"
                autoComplete="family-name"
                value={lastName}
                onChange={(e) => {
                  setLastName(e.target.value);
                  setProfileSaved(false);
                }}
                className="w-full rounded border border-slate-300 px-3 py-2"
              />
            </label>
            <button
              type="submit"
              disabled={profileSaving}
              className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
            >
              {profileSaving ? "Saving…" : "Save name"}
            </button>
          </form>
          {profileSaved ? (
            <p role="status" className="text-sm font-medium text-emerald-700">
              Name saved.
            </p>
          ) : null}
          {profileError ? (
            <p role="alert" className="text-sm font-medium text-red-700">
              {profileError}
            </p>
          ) : null}
        </section>
      ) : null}

      <PasswordChangeForm />

      <NotificationPreferencesSection />

      <section aria-labelledby="connections-heading" className="space-y-4">
        <h2 id="connections-heading" className="text-2xl font-bold">
          LMS connections
        </h2>
        <p className="text-slate-600">
          Connect a learning management system to import course rosters and
          submissions. Tokens are stored encrypted and never shown again.
        </p>

        {oauthNotice ? (
          <p role="status" className="text-sm font-medium text-emerald-700">
            {oauthNotice}
          </p>
        ) : null}

        {connections.length === 0 ? (
          <EmptyState
            title="No LMS connections"
            description="Add an LMS connection below, or use the offline fake provider for demos."
          />
        ) : (
          <ul className="space-y-3" aria-label="LMS connections">
            {connections.map((conn) => {
              const job = connJobs[conn.id];
              const jobActive = job !== undefined && isActive(job);
              const jobErrorEntry = jobErrors[conn.id];
              const errors =
                job && jobErrorEntry && jobErrorEntry.jobId === job.id
                  ? jobErrorEntry.errors
                  : [];
              return (
                <li
                  key={conn.id}
                  className="rounded-lg border border-slate-200 bg-white p-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <h2 className="font-semibold">
                        {providerLabel(specFor(conn.provider), conn.provider)}{" "}
                        connection
                      </h2>
                      <p className="text-sm text-slate-500">{conn.base_url}</p>
                      <p className={`text-sm font-medium ${STATUS_CLASS[conn.status]}`}>
                        {conn.status}
                        {jobActive ? " · syncing courses…" : ""}
                      </p>
                      {job && !jobActive ? (
                        <p className="text-sm text-slate-500">
                          Last sync job: {job.status}
                          {job.error ? ` — ${job.error}` : ""}
                        </p>
                      ) : null}
                      {errors.length > 0 ? (
                        <ul
                          aria-label="Sync errors"
                          className="mt-1 list-disc pl-5 text-sm text-red-700"
                        >
                          {errors.map((error, index) => (
                            <li key={index}>{error}</li>
                          ))}
                        </ul>
                      ) : null}
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      {specFor(conn.provider)?.credential === "oauth2" &&
                      conn.status !== "active" ? (
                        <button
                          type="button"
                          onClick={() => void startOAuth(conn)}
                          className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800"
                        >
                          Authorize
                        </button>
                      ) : null}
                      <button
                        type="button"
                        disabled={syncing === conn.id || jobActive}
                        onClick={() => void handleSync(conn)}
                        className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
                      >
                        {jobActive ? "Syncing…" : "Sync courses"}
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          if (specFor(conn.provider)?.credential === "oauth2") {
                            void handleReconnect(conn);
                            return;
                          }
                          setReconnectId(reconnectId === conn.id ? null : conn.id);
                          setReconnectToken("");
                          setReconnectBaseUrl("");
                        }}
                        className="rounded px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                      >
                        {specFor(conn.provider)?.credential === "oauth2"
                          ? "Re-authorize"
                          : "Reconnect"}
                      </button>
                      {confirmDeleteId === conn.id ? (
                        <>
                          <button
                            type="button"
                            onClick={() => void handleDelete(conn)}
                            className="rounded bg-red-700 px-3 py-2 text-sm font-medium text-white hover:bg-red-800"
                          >
                            Confirm delete
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteId(null)}
                            className="rounded px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
                          >
                            Cancel
                          </button>
                        </>
                      ) : (
                        <button
                          type="button"
                          onClick={() => setConfirmDeleteId(conn.id)}
                          className="rounded px-3 py-2 text-sm font-medium text-red-700 hover:bg-red-50"
                        >
                          Delete
                        </button>
                      )}
                    </div>
                  </div>

                  {reconnectId === conn.id ? (
                    <form
                      className="mt-4 flex flex-wrap items-end gap-3 border-t border-slate-100 pt-4"
                      onSubmit={(event) => {
                        event.preventDefault();
                        void handleReconnect(conn);
                      }}
                    >
                      {specFor(conn.provider)?.credential === "token" ? (
                        <label className="text-sm">
                          <span className="mb-1 block text-slate-600">
                            New API token (optional)
                          </span>
                          <input
                            type="password"
                            autoComplete="off"
                            value={reconnectToken}
                            onChange={(e) => setReconnectToken(e.target.value)}
                            className="w-64 rounded border border-slate-300 px-3 py-2"
                          />
                        </label>
                      ) : null}
                      <label className="text-sm">
                        <span className="mb-1 block text-slate-600">
                          New base URL (optional)
                        </span>
                        <input
                          type="url"
                          value={reconnectBaseUrl}
                          onChange={(e) => setReconnectBaseUrl(e.target.value)}
                          placeholder={conn.base_url}
                          className="w-64 rounded border border-slate-300 px-3 py-2"
                        />
                      </label>
                      <button
                        type="submit"
                        className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700"
                      >
                        Save
                      </button>
                    </form>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}

        {actionError ? (
          <p role="alert" className="text-sm font-medium text-red-700">
            {actionError}
          </p>
        ) : null}
      </section>

      <section aria-labelledby="add-connection-heading" className="space-y-4">
        <h2 id="add-connection-heading" className="text-xl font-semibold">
          Add a connection
        </h2>
        <form
          className="flex max-w-2xl flex-wrap items-end gap-3"
          onSubmit={(event) => void handleCreate(event)}
        >
          <label className="text-sm">
            <span className="mb-1 block text-slate-600">Provider</span>
            <select
              value={selectedProvider}
              onChange={(e) => {
                // Provider-specific fields don't carry across providers:
                // a stale token/URL from a token provider must not be
                // submitted for a credential-less one.
                setProvider(e.target.value);
                setBaseUrl("");
                setToken("");
                setFormError(null);
              }}
              className="rounded border border-slate-300 px-3 py-2"
            >
              {providers.map((p) => (
                <option key={p.key} value={p.key}>
                  {providerLabel(p, p.key)}
                </option>
              ))}
            </select>
          </label>
          <label className="grow text-sm">
            <span className="mb-1 block text-slate-600">Base URL</span>
            <input
              type="url"
              required={needsToken || needsOAuth}
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              placeholder={providerSpec?.default_base_url ?? "https://…"}
              className="w-full rounded border border-slate-300 px-3 py-2"
            />
          </label>
          {needsToken ? (
            <label className="grow text-sm">
              <span className="mb-1 block text-slate-600">API token</span>
              <input
                type="password"
                autoComplete="off"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                className="w-full rounded border border-slate-300 px-3 py-2"
              />
            </label>
          ) : null}
          <button
            type="submit"
            disabled={saving}
            className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-50"
          >
            {saving
              ? "Connecting…"
              : needsOAuth
                ? "Authorize with provider"
                : "Connect"}
          </button>
        </form>
        {formError ? (
          <p role="alert" className="text-sm font-medium text-red-700">
            {formError}
          </p>
        ) : null}
        {needsToken ? (
          <p className="text-sm text-slate-500">
            {selectedProvider === "canvas"
              ? "In Canvas, create a token under Account → Settings → New Access Token. "
              : ""}
            {selectedProvider === "moodle"
              ? "In Moodle, create a web-service token under Site administration → Plugins → Web services → Manage tokens. "
              : ""}
            The token is verified against {providerSpec?.name ?? "the provider"} when
            you connect.
          </p>
        ) : null}
        {needsOAuth ? (
          <p className="text-sm text-slate-500">
            You will be redirected to {providerSpec?.name ?? "the provider"} to
            sign in and grant access. The connection is verified when the
            authorization completes.
          </p>
        ) : null}
      </section>
    </div>
  );
}
