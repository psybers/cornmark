import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ResetPasswordPage } from "./ResetPasswordPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/reset-password/uid123/token123"]}>
      <Routes>
        <Route path="/reset-password/:uid/:token" element={<ResetPasswordPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

function fillForm(password = "a-new-passphrase", confirm = password) {
  fireEvent.change(screen.getByLabelText("New password"), { target: { value: password } });
  fireEvent.change(screen.getByLabelText("Confirm new password"), {
    target: { value: confirm },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ResetPasswordPage", () => {
  it("submits uid, token, and matching passwords", async () => {
    const bodies: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string, init?: RequestInit) => {
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
        if (url === "/api/v1/auth/password-reset/confirm/") {
          bodies.push(JSON.parse(String(init?.body)));
          return Promise.resolve(new Response(null, { status: 204 }));
        }
        return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
      }),
    );

    renderPage();
    fillForm();
    fireEvent.click(screen.getByRole("button", { name: "Reset password" }));

    expect(await screen.findByText(/Your password has been reset/)).toBeInTheDocument();
    expect(bodies).toEqual([
      {
        uid: "uid123",
        token: "token123",
        new_password: "a-new-passphrase",
        new_password_confirm: "a-new-passphrase",
      },
    ]);
    expect(screen.getByRole("link", { name: "Log in" })).toHaveAttribute("href", "/login");
  });

  it("requires matching passwords locally", async () => {
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
      return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPage();
    fillForm("a-new-passphrase", "different-passphrase");
    fireEvent.click(screen.getByRole("button", { name: "Reset password" }));

    expect(await screen.findByText("Passwords do not match.")).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes("/password-reset/confirm/")),
    ).toBe(false);
  });

  it("shows the invalid-or-expired link error returned by the API", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string) => {
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
        if (url === "/api/v1/auth/password-reset/confirm/") {
          return Promise.resolve(
            jsonResponse(
              {
                code: "validation_error",
                detail: "This password reset link is invalid or expired. Request a new one.",
                request_id: "r1",
              },
              400,
            ),
          );
        }
        return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
      }),
    );

    renderPage();
    fillForm();
    fireEvent.click(screen.getByRole("button", { name: "Reset password" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("invalid or expired");
    expect(screen.getByRole("link", { name: "Request another reset" })).toHaveAttribute(
      "href",
      "/forgot-password",
    );
  });
});
