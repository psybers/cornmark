import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ForgotPasswordPage } from "./ForgotPasswordPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderPage() {
  return render(
    <MemoryRouter>
      <ForgotPasswordPage />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ForgotPasswordPage", () => {
  it("submits the email and shows the uniform anti-enumeration response", async () => {
    const bodies: unknown[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((url: string, init?: RequestInit) => {
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
        if (url === "/api/v1/auth/password-reset/") {
          bodies.push(JSON.parse(String(init?.body)));
          return Promise.resolve(
            jsonResponse({
              detail:
                "If an account exists for that email address, a password reset link has been sent.",
            }),
          );
        }
        return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
      }),
    );

    renderPage();
    fireEvent.change(screen.getByLabelText("Email address"), {
      target: { value: "person@example.edu" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send reset link" }));

    expect(
      await screen.findByText(/If an account exists for that email address/),
    ).toBeInTheDocument();
    expect(bodies).toEqual([{ email: "person@example.edu" }]);
    expect(screen.queryByLabelText("Email address")).not.toBeInTheDocument();
  });

  it("validates the email locally without revealing account existence", async () => {
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
      return Promise.resolve(jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderPage();
    fireEvent.click(screen.getByRole("button", { name: "Send reset link" }));

    expect(await screen.findByText("Enter your email address.")).toBeInTheDocument();
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).includes("/password-reset/")),
    ).toBe(false);
  });
});
