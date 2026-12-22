import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError, getHealth } from "./client";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("api client", () => {
  it("getHealth fetches the typed health endpoint with credentials", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ status: "ok" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const health = await getHealth();
    expect(health).toEqual({ status: "ok" });
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/health/",
      expect.objectContaining({ credentials: "include" }),
    );
  });

  it("throws ApiError with envelope fields on failure", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            code: "unauthenticated",
            detail: "Authentication credentials were not provided.",
            request_id: "abc123",
          }),
          { status: 401, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );

    const error = await getHealth().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    const apiError = error as ApiError;
    expect(apiError.status).toBe(401);
    expect(apiError.code).toBe("unauthenticated");
    expect(apiError.requestId).toBe("abc123");
    expect(apiError.message).toContain("credentials");
  });
});

describe("unauthenticated redirect", () => {
  function unauthorized(): Response {
    return new Response(
      JSON.stringify({
        code: "unauthenticated",
        detail: "Authentication credentials were not provided.",
        request_id: "abc123",
      }),
      { status: 401, headers: { "Content-Type": "application/json" } },
    );
  }

  it("dispatches cornmark:unauthenticated on 401 for protected paths", async () => {
    const { apiFetch } = await import("./client");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(unauthorized()));
    const listener = vi.fn();
    window.addEventListener("cornmark:unauthenticated", listener);
    try {
      await apiFetch("/api/v1/courses/").catch(() => {});
      expect(listener).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener("cornmark:unauthenticated", listener);
    }
  });

  it("does not dispatch for the public health/config endpoints", async () => {
    const { getAppConfig, getHealth } = await import("./client");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(unauthorized()));
    const listener = vi.fn();
    window.addEventListener("cornmark:unauthenticated", listener);
    try {
      await getHealth().catch(() => {});
      await getAppConfig().catch(() => {});
      expect(listener).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener("cornmark:unauthenticated", listener);
    }
  });
});

describe("observer request context", () => {
  function jsonResponse(body: unknown): Response {
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }

  it("carries the explicit observer target on safe and unsafe learner requests", async () => {
    vi.resetModules();
    const observer = await import("../lib/observer");
    const { apiFetch } = await import("./client");
    observer.setActiveObservation("7", 51);
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse([]))
      .mockResolvedValueOnce(jsonResponse({ csrf_token: "csrf-observer" }))
      .mockResolvedValueOnce(jsonResponse({ ok: true }));
    vi.stubGlobal("fetch", fetchMock);

    try {
      await apiFetch("/api/v1/learner/courses/7/code-projects/");
      await apiFetch("/api/v1/learner/courses/7/code-projects/3/submissions/", {
        method: "POST",
        body: JSON.stringify({}),
      });

      expect(fetchMock.mock.calls[0][0]).toBe(
        "/api/v1/learner/courses/7/code-projects/?observed_enrollment=51",
      );
      expect(fetchMock.mock.calls[2][0]).toBe(
        "/api/v1/learner/courses/7/code-projects/3/submissions/?observed_enrollment=51",
      );
    } finally {
      observer.clearActiveObservation();
    }
  });
});

describe("CSRF handling", () => {
  function jsonResponse(body: unknown, status = 200): Response {
    return new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  }

  async function freshClient() {
    vi.resetModules();
    return import("./client");
  }

  it("login fetches the CSRF token once, then posts with X-CSRFToken", async () => {
    const { login } = await freshClient();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({ csrf_token: "csrf-123" }),
      )
      .mockResolvedValueOnce(
        jsonResponse({ id: "1", email: "a@b.com", first_name: "", last_name: "", is_superuser: false }),
      );
    vi.stubGlobal("fetch", fetchMock);

    await login("a@b.com", "pw");

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/auth/csrf/");
    const [, loginInit] = fetchMock.mock.calls[1];
    expect(loginInit.headers).toMatchObject({ "X-CSRFToken": "csrf-123" });
    expect(JSON.parse(String(loginInit.body))).toEqual({ email: "a@b.com", password: "pw" });
  });

  it("GET requests do not fetch a CSRF token", async () => {
    const { getHealth } = await freshClient();
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ status: "ok" }));
    vi.stubGlobal("fetch", fetchMock);

    await getHealth();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/v1/health/");
  });

  it("retries once with a fresh token after a csrf_failed response", async () => {
    const { login } = await freshClient();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse({ csrf_token: "stale" }))
      .mockResolvedValueOnce(
        jsonResponse({ code: "csrf_failed", detail: "CSRF verification failed.", request_id: "r1" }, 403),
      )
      .mockResolvedValueOnce(jsonResponse({ csrf_token: "fresh" }))
      .mockResolvedValueOnce(
        jsonResponse({ id: "1", email: "a@b.com", first_name: "", last_name: "", is_superuser: false }),
      );
    vi.stubGlobal("fetch", fetchMock);

    await login("a@b.com", "pw");
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(fetchMock.mock.calls[3][1].headers).toMatchObject({ "X-CSRFToken": "fresh" });
  });
});

describe("paginated list helpers", () => {
  function jsonResponse(body: unknown): Response {
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }

  it("listAllRoster follows next links until exhausted", async () => {
    const { listAllRoster } = await import("./client");
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          count: 2,
          next: "http://localhost/api/v1/courses/7/roster/?page=2",
          results: [{ id: 1 }],
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({ count: 2, next: null, results: [{ id: 2 }] }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const rows = await listAllRoster("7");
    expect(rows).toEqual([{ id: 1 }, { id: 2 }]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1][0]).toBe("/api/v1/courses/7/roster/?page=2");
  });

  it("listAllCourseJobs follows next links until exhausted", async () => {
    const { listAllCourseJobs } = await import("./client");
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        jsonResponse({
          count: 2,
          next: "http://localhost/api/v1/courses/7/jobs/?page=2",
          results: [{ id: 1, kind: "lms.roster_sync" }],
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({ count: 2, next: null, results: [{ id: 2, kind: "lms.course_metadata" }] }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const jobs = await listAllCourseJobs("7");
    expect(jobs.map((job) => job.id)).toEqual([1, 2]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[1][0]).toBe("/api/v1/courses/7/jobs/?page=2");
  });
});
