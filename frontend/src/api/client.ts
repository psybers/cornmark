/**
 * Typed API client for the Gradely REST API.
 *
 * Types are generated from contracts/openapi.json (see `pnpm api:types`);
 * regenerate them whenever the backend contract changes and run the drift
 * check (`scripts/check-api-drift.sh`). Session cookies are sent
 * automatically; unsafe requests must include the CSRF token (Phase 1 adds
 * the bootstrap endpoint — see ADR 0006/0012).
 */

import type { paths } from "./schema";

export type HealthResponse =
  paths["/api/v1/health/"]["get"]["responses"][200]["content"]["application/json"];

/** Error envelope returned by the API: {code, detail, field_errors?, request_id}. */
export interface ApiErrorBody {
  code: string;
  detail: string;
  field_errors?: Record<string, unknown>;
  request_id: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string;
  readonly fieldErrors?: Record<string, unknown>;

  constructor(status: number, body: ApiErrorBody) {
    super(body.detail);
    this.name = "ApiError";
    this.status = status;
    this.code = body.code;
    this.requestId = body.request_id;
    this.fieldErrors = body.field_errors;
  }
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    credentials: "include",
    ...init,
    headers: {
      Accept: "application/json",
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
  });

  const body: unknown = await response.json().catch(() => null);

  if (!response.ok) {
    const errorBody = body as Partial<ApiErrorBody> | null;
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
