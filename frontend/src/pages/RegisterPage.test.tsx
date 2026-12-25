import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RegisterPage } from "./RegisterPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderRegister() {
  return render(
    <MemoryRouter initialEntries={["/register"]}>
      <Routes>
        <Route path="/register" element={<RegisterPage />} />
        <Route path="/login" element={<div>Login page</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

function fillForm(overrides: { password?: string; confirm?: string } = {}) {
  fireEvent.change(screen.getByLabelText("Email address"), {
    target: { value: "student@example.com" },
  });
  fireEvent.change(screen.getByLabelText("Name"), {
    target: { value: "Claimed Student" },
  });
  fireEvent.change(screen.getByLabelText("Password", { exact: true }), {
    target: { value: overrides.password ?? "a-good-passphrase" },
  });
  fireEvent.change(screen.getByLabelText("Confirm password"), {
    target: { value: overrides.confirm ?? overrides.password ?? "a-good-passphrase" },
  });
}

function stubRegistrationFetch(
  handler?: (body: unknown) => Response,
): ReturnType<typeof vi.fn> {
  const posts: unknown[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/registrations/" && init?.method === "POST") {
      posts.push(JSON.parse(String(init.body)));
      return Promise.resolve(
        handler
          ? handler(JSON.parse(String(init.body)))
          : jsonResponse({ status: "pending" }, 201),
      );
    }
    return Promise.resolve(
      jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("RegisterPage", () => {
  it("frames registration as reusable course access, not code-project-only access", () => {
    stubRegistrationFetch();
    renderRegister();

    expect(
      screen.getByRole("heading", { name: "Register as a student" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/access to multiple courses/)).toBeInTheDocument();
    expect(
      screen.getByText(/required when you request to join a course/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/prefill future signed-in join forms/),
    ).toBeInTheDocument();
  });

  it("directs a completed registration to enter a course invite", async () => {
    stubRegistrationFetch();
    renderRegister();
    fillForm();
    fireEvent.click(screen.getByRole("button", { name: "Register" }));

    expect(
      await screen.findByRole("heading", { name: "Registration received" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Enter an invite code" }),
    ).toHaveAttribute("href", "/join");
  });

  it("submits registration and shows the uniform pending state", async () => {
    const fetchMock = stubRegistrationFetch();
    renderRegister();
    fillForm();
    fireEvent.click(screen.getByRole("button", { name: "Register" }));

    expect(
      await screen.findByRole("heading", { name: "Registration received" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/cannot sign in until an instructor or TA approves/i),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Log in" })).toHaveAttribute(
      "href",
      "/login",
    );

    const post = (fetchMock.mock.calls as unknown as [string, RequestInit?][]).find(
      ([url, init]) => url === "/api/v1/registrations/" && init?.method === "POST",
    );
    expect(post).toBeDefined();
    // The confirm-password field is client-side only and never sent.
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      email: "student@example.com",
      name: "Claimed Student",
      password: "a-good-passphrase",
    });
  });

  it("sends the optional student ID when provided", async () => {
    const fetchMock = stubRegistrationFetch();
    renderRegister();
    fillForm();
    fireEvent.change(screen.getByLabelText(/Student ID/), {
      target: { value: "  S00123  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Register" }));

    expect(
      await screen.findByRole("heading", { name: "Registration received" }),
    ).toBeInTheDocument();
    const post = (fetchMock.mock.calls as unknown as [string, RequestInit?][]).find(
      ([url, init]) => url === "/api/v1/registrations/" && init?.method === "POST",
    );
    expect(JSON.parse(String(post?.[1]?.body))).toEqual({
      email: "student@example.com",
      name: "Claimed Student",
      password: "a-good-passphrase",
      student_id: "S00123",
    });
  });

  it("shows an API error and preserves input on failure", async () => {
    stubRegistrationFetch(() =>
      jsonResponse(
        {
          code: "throttled",
          detail: "Request was throttled. Try again later.",
          request_id: "r1",
        },
        429,
      ),
    );
    renderRegister();
    fillForm();
    fireEvent.click(screen.getByRole("button", { name: "Register" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Request was throttled. Try again later.",
    );
    expect(screen.getByLabelText("Email address")).toHaveValue(
      "student@example.com",
    );
    expect(screen.getByLabelText("Name")).toHaveValue("Claimed Student");
    expect(screen.getByLabelText("Password", { exact: true })).toHaveValue(
      "a-good-passphrase",
    );
    expect(screen.getByRole("button", { name: "Register" })).toBeEnabled();
  });

  it("shows field errors from the error envelope", async () => {
    stubRegistrationFetch(() =>
      jsonResponse(
        {
          code: "validation_error",
          detail: "Invalid input.",
          field_errors: { password: ["This password is too common."] },
          request_id: "r2",
        },
        400,
      ),
    );
    renderRegister();
    fillForm({ password: "password123", confirm: "password123" });
    fireEvent.click(screen.getByRole("button", { name: "Register" }));

    const passwordInput = screen.getByLabelText("Password", { exact: true });
    expect(await screen.findByText("This password is too common.")).toBeInTheDocument();
    expect(passwordInput).toHaveAttribute("aria-invalid", "true");
    expect(passwordInput).toHaveAccessibleDescription(
      "At least 8 characters. This password is too common.",
    );
  });

  it("shows every field error from one response at once", async () => {
    stubRegistrationFetch(() =>
      jsonResponse(
        {
          code: "validation_error",
          detail: "Invalid input.",
          field_errors: {
            email: ["Only email addresses at the allowed domain (@example.edu) may register."],
            password: ["This password is too common."],
          },
          request_id: "r5",
        },
        400,
      ),
    );
    renderRegister();
    // Native constraint validation is disabled so the API's combined
    // field errors are what the user sees.
    expect(screen.getByRole("button", { name: "Register" }).closest("form")).toHaveAttribute(
      "novalidate",
    );
    fillForm({ password: "password123", confirm: "password123" });
    fireEvent.click(screen.getByRole("button", { name: "Register" }));

    expect(
      await screen.findByText(/Only email addresses at the allowed domain/),
    ).toBeInTheDocument();
    expect(screen.getByText("This password is too common.")).toBeInTheDocument();
    expect(screen.getByLabelText("Email address")).toHaveAttribute(
      "aria-invalid",
      "true",
    );
    expect(screen.getByLabelText("Password", { exact: true })).toHaveAttribute(
      "aria-invalid",
      "true",
    );
  });

  it("clears a field error when the field is edited", async () => {
    stubRegistrationFetch(() =>
      jsonResponse(
        {
          code: "validation_error",
          detail: "Invalid input.",
          field_errors: { email: ["Enter a valid email address."] },
          request_id: "r3",
        },
        400,
      ),
    );
    renderRegister();
    fillForm();
    fireEvent.click(screen.getByRole("button", { name: "Register" }));

    expect(
      await screen.findByText("Enter a valid email address."),
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Email address"), {
      target: { value: "fixed@example.com" },
    });
    expect(
      screen.queryByText("Enter a valid email address."),
    ).not.toBeInTheDocument();
    expect(screen.getByLabelText("Email address")).not.toHaveAttribute(
      "aria-invalid",
    );
  });

  it("falls back to the banner for field keys with no matching input", async () => {
    stubRegistrationFetch(() =>
      jsonResponse(
        {
          code: "validation_error",
          detail: "Invalid input.",
          field_errors: { non_field_errors: ["Something went wrong."] },
          request_id: "r4",
        },
        400,
      ),
    );
    renderRegister();
    fillForm();
    fireEvent.click(screen.getByRole("button", { name: "Register" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Invalid input. (non_field_errors: Something went wrong.)",
    );
  });

  it("rejects mismatched passwords without calling the API", async () => {
    const fetchMock = stubRegistrationFetch();
    renderRegister();
    fillForm({ confirm: "different-passphrase" });
    fireEvent.click(screen.getByRole("button", { name: "Register" }));

    const confirmInput = screen.getByLabelText("Confirm password");
    expect(await screen.findByText("Passwords do not match.")).toBeInTheDocument();
    expect(confirmInput).toHaveAttribute("aria-invalid", "true");
    const post = (fetchMock.mock.calls as unknown as [string, RequestInit?][]).find(
      ([url]) => url === "/api/v1/registrations/",
    );
    expect(post).toBeUndefined();
  });

  it("links to login for existing accounts", () => {
    stubRegistrationFetch();
    renderRegister();
    expect(
      screen.getByRole("link", { name: "Log in" }),
    ).toBeInTheDocument();
  });
});
