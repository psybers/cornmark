import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LtiDeepLinkPage } from "./LtiDeepLinkPage";

const STATE = "signed-picker-state";

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function stubCourses(courses: { id: number; name: string }[]) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith("/api/v1/auth/csrf/")) {
        return jsonResponse({ csrf_token: "csrf" });
      }
      if (url.startsWith("/api/v1/lti/deep-link/courses/")) {
        return jsonResponse({
          courses,
          context: { id: "ctx-1", title: "Biology 101" },
        });
      }
      if (url === "/api/v1/lti/deep-link/complete/" && init?.method === "POST") {
        return jsonResponse({
          return_url: "https://lms.example.com/dl/return",
          jwt: "response.jwt.here",
        });
      }
      return jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404);
    }),
  );
}

function renderPage(search = `?state=${STATE}`) {
  return render(
    <MemoryRouter initialEntries={[`/lti/deep-link${search}`]}>
      <LtiDeepLinkPage />
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("LtiDeepLinkPage", () => {
  it("lists instructor courses and submits the deep-link response", async () => {
    stubCourses([{ id: 7, name: "Bio 101" }]);
    const submit = vi
      .spyOn(HTMLFormElement.prototype, "submit")
      .mockImplementation(() => {});
    const user = userEvent.setup();
    renderPage();

    const button = await screen.findByRole("button", { name: "Bio 101" });
    await user.click(button);

    expect(submit).toHaveBeenCalled();
    const form = submit.mock.instances[0] as HTMLFormElement;
    expect(form.action).toBe("https://lms.example.com/dl/return");
    const jwtInput = form.querySelector<HTMLInputElement>("input[name=JWT]");
    expect(jwtInput?.value).toBe("response.jwt.here");
  });

  it("shows an empty state when the user instructs no courses", async () => {
    stubCourses([]);
    renderPage();
    expect(
      await screen.findByText(/don't instruct any CornMark courses/),
    ).toBeInTheDocument();
  });

  it("shows an error when state is missing", () => {
    stubCourses([]);
    renderPage("");
    expect(screen.getByRole("alert")).toHaveTextContent("Missing deep-link state");
  });
});
