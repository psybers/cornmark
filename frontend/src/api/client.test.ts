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
