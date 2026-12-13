import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AccountMenu } from "./AccountMenu";

const CURRENT_USER = {
  id: "1",
  email: "instructor@example.com",
  first_name: "Sam",
  last_name: "Instructor",
  is_superuser: false,
  is_learner: false,
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderShell() {
  return render(
    <MemoryRouter initialEntries={["/a"]}>
      <Routes>
        <Route
          path="*"
          element={
            <>
              <AccountMenu />
              <Link to="/b">Navigate</Link>
            </>
          }
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("AccountMenu", () => {
  it("shows the log-in link when unauthenticated", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse(
          { code: "unauthenticated", detail: "no", request_id: "r" },
          401,
        ),
      ),
    );
    renderShell();
    expect(await screen.findByRole("link", { name: "Log in" })).toBeInTheDocument();
  });

  it("updates to the signed-in user after navigation (login without reload)", async () => {
    let meCalls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/v1/auth/me/") {
          meCalls += 1;
          // First probe (mount) is unauthenticated; after "login" it succeeds.
          return Promise.resolve(
            meCalls === 1
              ? jsonResponse({ code: "unauthenticated", detail: "no", request_id: "r" }, 401)
              : jsonResponse(CURRENT_USER),
          );
        }
        return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
      }),
    );

    renderShell();
    expect(await screen.findByRole("link", { name: "Log in" })).toBeInTheDocument();

    // Simulate post-login navigation: AppShell stays mounted, only the
    // location changes — the menu must refetch /me/ and update.
    fireEvent.click(screen.getByRole("link", { name: "Navigate" }));

    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Log out" })).toBeInTheDocument(),
    );
    expect(meCalls).toBeGreaterThanOrEqual(2);
  });

  it("highlights the Settings link while on a settings route", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/v1/auth/me/") {
          return Promise.resolve(jsonResponse(CURRENT_USER));
        }
        return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
      }),
    );
    render(
      <MemoryRouter initialEntries={["/settings"]}>
        <Routes>
          <Route path="*" element={<AccountMenu />} />
        </Routes>
      </MemoryRouter>,
    );
    const settings = await screen.findByRole("link", { name: "Settings" });
    expect(settings).toHaveClass("bg-slate-100");
    const help = screen.getByRole("link", { name: "Help" });
    expect(help).not.toHaveClass("bg-slate-100");
  });

  it("aligns the logout button padding with the neighboring nav links", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/v1/auth/me/") {
          return Promise.resolve(jsonResponse(CURRENT_USER));
        }
        return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
      }),
    );
    render(
      <MemoryRouter initialEntries={["/settings"]}>
        <Routes>
          <Route path="*" element={<AccountMenu />} />
        </Routes>
      </MemoryRouter>,
    );
    const logout = await screen.findByRole("button", { name: "Log out" });
    // Matches the px-3 py-2 padding of the neighboring Settings/Help links.
    expect(logout).toHaveClass("px-3", "py-2");
    expect(logout).not.toHaveClass("px-4");
  });

  it("links learners to the learner settings page", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/v1/auth/me/") {
          return Promise.resolve(jsonResponse({ ...CURRENT_USER, is_learner: true }));
        }
        return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
      }),
    );
    renderShell();
    expect(await screen.findByRole("button", { name: "Log out" })).toBeInTheDocument();
    const settings = screen.getByRole("link", { name: "Settings" });
    expect(settings).toHaveAttribute("href", "/learner/settings");
  });

  it("clears the user when a later /me/ probe returns 401 (expired session)", async () => {
    let meCalls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/v1/auth/me/") {
          meCalls += 1;
          return Promise.resolve(
            meCalls === 1
              ? jsonResponse(CURRENT_USER)
              : jsonResponse({ code: "unauthenticated", detail: "expired", request_id: "r" }, 401),
          );
        }
        return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
      }),
    );

    renderShell();
    expect(await screen.findByRole("button", { name: "Log out" })).toBeInTheDocument();

    // Session expires between navigations; the next probe must clear the menu.
    fireEvent.click(screen.getByRole("link", { name: "Navigate" }));

    await waitFor(() =>
      expect(screen.getByRole("link", { name: "Log in" })).toBeInTheDocument(),
    );
    expect(screen.queryByRole("button", { name: "Log out" })).not.toBeInTheDocument();
  });
});
