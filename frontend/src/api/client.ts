/**
 * Typed API client for the Gradely REST API.
 *
 * Types are generated from contracts/openapi.json (see `pnpm api:types`);
 * regenerate them whenever the backend contract changes and run the drift
 * check (`scripts/check-api-drift.sh`). Session cookies are sent
 * automatically; unsafe requests fetch the CSRF token from
 * `/api/v1/auth/csrf/` once and send it in `X-CSRFToken` (ADR 0003/0012).
 */

import type { components, paths } from "./schema";

export type HealthResponse =
  paths["/api/v1/health/"]["get"]["responses"][200]["content"]["application/json"];

export type CsrfTokenResponse =
  paths["/api/v1/auth/csrf/"]["get"]["responses"][200]["content"]["application/json"];

export type LoginRequest =
  paths["/api/v1/auth/login/"]["post"]["requestBody"]["content"]["application/json"];

export type LoginResponse =
  paths["/api/v1/auth/login/"]["post"]["responses"][200]["content"]["application/json"];

export type CurrentUser =
  paths["/api/v1/auth/me/"]["get"]["responses"][200]["content"]["application/json"];

/** Error envelope returned by the API: {code, detail, field_errors?, request_id}. */
export type ApiErrorBody = components["schemas"]["ErrorEnvelope"];

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string;
  readonly fieldErrors?: ApiErrorBody["field_errors"];

  constructor(status: number, body: ApiErrorBody) {
    super(body.detail);
    this.name = "ApiError";
    this.status = status;
    this.code = body.code;
    this.requestId = body.request_id;
    this.fieldErrors = body.field_errors;
  }
}

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

let csrfToken: string | null = null;
let csrfTokenPromise: Promise<string> | null = null;

/** Fetch (and cache) the CSRF token; concurrent callers share one request. */
function ensureCsrfToken(): Promise<string> {
  if (csrfToken) {
    return Promise.resolve(csrfToken);
  }
  csrfTokenPromise ??= apiFetch<CsrfTokenResponse>("/api/v1/auth/csrf/")
    .then((body) => {
      csrfToken = body.csrf_token;
      return csrfToken;
    })
    .finally(() => {
      csrfTokenPromise = null;
    });
  return csrfTokenPromise;
}

export async function apiFetch<T>(path: string, init?: RequestInit, retried = false): Promise<T> {
  const method = (init?.method ?? "GET").toUpperCase();
  const unsafe = !SAFE_METHODS.has(method);
  const token = unsafe ? await ensureCsrfToken() : null;

  const response = await fetch(path, {
    credentials: "include",
    ...init,
    headers: {
      Accept: "application/json",
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...(token ? { "X-CSRFToken": token } : {}),
      ...init?.headers,
    },
  });

  const body: unknown = await response.json().catch(() => null);

  if (!response.ok) {
    const errorBody = body as Partial<ApiErrorBody> | null;
    // A stale CSRF token (e.g. after session rotation) gets one retry.
    if (!retried && response.status === 403 && errorBody?.code === "csrf_failed") {
      csrfToken = null;
      return apiFetch<T>(path, init, true);
    }
    throw new ApiError(response.status, {
      code: errorBody?.code ?? "unknown_error",
      detail: errorBody?.detail ?? `Request failed with status ${response.status}.`,
      field_errors: errorBody?.field_errors,
      request_id: errorBody?.request_id ?? "",
    });
  }

  return body as T;
}

export function getHealth(): Promise<HealthResponse> {
  return apiFetch<HealthResponse>("/api/v1/health/");
}

export function getCsrfToken(): Promise<CsrfTokenResponse> {
  return apiFetch<CsrfTokenResponse>("/api/v1/auth/csrf/");
}

export function getMe(): Promise<CurrentUser> {
  return apiFetch<CurrentUser>("/api/v1/auth/me/");
}

export async function login(email: string, password: string): Promise<LoginResponse> {
  const payload: LoginRequest = { email, password };
  const user = await apiFetch<LoginResponse>("/api/v1/auth/login/", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  // Django rotates the CSRF token when the session key cycles on login, so
  // the cached token is stale immediately afterwards.
  csrfToken = null;
  return user;
}

export function logout(): Promise<void> {
  return apiFetch<void>("/api/v1/auth/logout/", { method: "POST" });
}
