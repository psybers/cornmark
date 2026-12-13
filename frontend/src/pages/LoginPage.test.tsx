import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LoginPage } from "./LoginPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const CURRENT_USER = {
  id: "1",
  email: "a@b.com",
  first_name: "",
  last_name: "",
  is_superuser: false,
};

function renderLogin(initialEntry = "/login") {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/join/:token" element={<div>Join invite</div>} />
        <Route path="/" element={<div>Dashboard</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

function fillAndSubmit(email: string, password: string) {
  fireEvent.change(screen.getByLabelText("Email address"), { target: { value: email } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: password } });
  fireEvent.click(screen.getByRole("button", { name: "Log in" }));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("LoginPage", () => {
  it("distinguishes staff account creation from student self-registration", () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/v1/config/") return Promise.resolve(jsonResponse({ demo_mode: false }));
        return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
      }),
    );

    renderLogin();

    expect(
      screen.getByText(/Instructor and TA accounts are created by your administrator/),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Register as a student" }),
    ).toHaveAttribute("href", "/register");
    expect(
      screen.getByRole("link", { name: "Forgot your password?" }),
    ).toHaveAttribute("href", "/forgot-password");
    expect(
      screen.queryByRole("link", { name: "Register for code projects" }),
    ).not.toBeInTheDocument();
  });

  it("validates required fields through the structured error wiring", async () => {
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url === "/api/v1/config/") return Promise.resolve(jsonResponse({ demo_mode: false }));
      return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    renderLogin();

    fireEvent.click(screen.getByRole("button", { name: "Log in" }));

    expect(await screen.findByText("Enter your email address.")).toBeInTheDocument();
    expect(screen.getByText("Enter your password.")).toBeInTheDocument();
    expect(screen.getByLabelText("Email address")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByLabelText("Password")).toHaveAttribute("aria-invalid", "true");
    // No login attempt is made with missing credentials.
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes("/auth/login/")),
    ).toBe(false);
  });

  it("submits credentials and navigates home on success", async () => {
    const loginBodies: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string, init?: RequestInit) => {
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
        if (url === "/api/v1/auth/login/") {
          loginBodies.push(JSON.parse(String(init?.body)));
          return Promise.resolve(jsonResponse(CURRENT_USER));
        }
        return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
      }),
    );

    renderLogin();
    fillAndSubmit("a@b.com", "pw");

    await waitFor(() => expect(screen.getByText("Dashboard")).toBeInTheDocument());
    expect(loginBodies).toEqual([{ email: "a@b.com", password: "pw" }]);
  });

  it("returns to an internal invite path supplied in the query string", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
        if (url === "/api/v1/auth/login/") return Promise.resolve(jsonResponse(CURRENT_USER));
        return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
      }),
    );

    renderLogin(`/login?from=${encodeURIComponent("/join/invite-token")}`);
    fillAndSubmit("a@b.com", "pw");

    expect(await screen.findByText("Join invite")).toBeInTheDocument();
  });

  it("ignores external redirect targets supplied in the query string", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
        if (url === "/api/v1/auth/login/") return Promise.resolve(jsonResponse(CURRENT_USER));
        return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
      }),
    );

    renderLogin(`/login?from=${encodeURIComponent("https://evil.example/")}`);
    fillAndSubmit("a@b.com", "pw");

    expect(await screen.findByText("Dashboard")).toBeInTheDocument();
  });

  it("ignores backslash protocol-relative redirect targets", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
        if (url === "/api/v1/auth/login/") return Promise.resolve(jsonResponse(CURRENT_USER));
        return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
      }),
    );

    renderLogin(`/login?from=${encodeURIComponent("/\\evil.example/")}`);
    fillAndSubmit("a@b.com", "pw");

    expect(await screen.findByText("Dashboard")).toBeInTheDocument();
  });

  it("shows the API error message on failed login", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
        if (url === "/api/v1/auth/login/") {
          return Promise.resolve(
            jsonResponse(
              {
                code: "authentication_failed",
                detail: "Invalid email or password.",
                request_id: "r1",
              },
              401,
            ),
          );
        }
        return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
      }),
    );

    renderLogin();
    fillAndSubmit("a@b.com", "wrong");

    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password.");
    expect(screen.getByRole("button", { name: "Log in" })).toBeEnabled();
  });

  it("lists seeded demo accounts when the deployment reports demo mode", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/v1/config/") return Promise.resolve(jsonResponse({ demo_mode: true }));
        return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
      }),
    );

    renderLogin();

    expect(await screen.findByText("Demo mode is enabled.")).toBeInTheDocument();
    expect(screen.getByText("instructor@demo.cornmark.com")).toBeInTheDocument();
    expect(screen.getByText("ta@demo.cornmark.com")).toBeInTheDocument();
    expect(screen.getByText("blake.student@demo.cornmark.com")).toBeInTheDocument();
    expect(screen.getByText("cornmark-demo")).toBeInTheDocument();
  });

  it("hides the demo note when demo mode is off", async () => {
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url === "/api/v1/config/") return Promise.resolve(jsonResponse({ demo_mode: false }));
      return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderLogin();

    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([url]) => url === "/api/v1/config/")).toBe(true),
    );
    expect(screen.queryByText("Demo mode is enabled.")).not.toBeInTheDocument();
  });
});
