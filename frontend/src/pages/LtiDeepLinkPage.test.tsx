import { render, screen, waitFor } from "@testing-library/react";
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

function stubApi(handlers: {
  courses?: unknown;
  assignments?: unknown;
  onComplete?: (body: unknown) => void;
}) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.startsWith("/api/v1/auth/csrf/")) {
        return jsonResponse({ csrf_token: "csrf" });
      }
      if (url.startsWith("/api/v1/lti/deep-link/courses/")) {
        return jsonResponse(
          handlers.courses ?? {
            mode: "course",
            courses: [],
            context: { id: "ctx-1", title: "Biology 101" },
          },
        );
      }
      if (url.startsWith("/api/v1/lti/deep-link/assignments/")) {
        return jsonResponse(
          handlers.assignments ?? {
            course: { id: 7, name: "Bio 101" },
            accept_lineitem: true,
            assignments: [],
          },
        );
      }
      if (url === "/api/v1/lti/deep-link/complete/" && init?.method === "POST") {
        handlers.onComplete?.(JSON.parse(String(init.body)));
        return jsonResponse({
          return_url: "https://lms.example.com/dl/return",
          jwt: "response.jwt.here",
        });
      }
      return jsonResponse({ code: "not_found", detail: "nf", request_id: "" }, 404);
    }),
  );
}

function stubCourses(courses: { id: number; name: string }[]) {
  stubApi({
    courses: {
      mode: "course",
      courses,
      context: { id: "ctx-1", title: "Biology 101" },
    },
  });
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

  it("lists unlinked assignments in assignment mode and completes with the id", async () => {
    let posted: unknown = null;
    stubApi({
      courses: {
        mode: "assignment",
        course: { id: 7, name: "Bio 101" },
        context: { id: "ctx-1", title: "Biology 101" },
        accept_lineitem: true,
      },
      assignments: {
        course: { id: 7, name: "Bio 101" },
        accept_lineitem: true,
        assignments: [{ id: 42, name: "Draft Quiz", points_possible: "20.00" }],
      },
      onComplete: (body) => {
        posted = body;
      },
    });
    const submit = vi
      .spyOn(HTMLFormElement.prototype, "submit")
      .mockImplementation(() => {});
    const user = userEvent.setup();
    renderPage();

    const button = await screen.findByRole("button", { name: /Draft Quiz/ });
    await user.click(button);

    expect(submit).toHaveBeenCalled();
    expect(posted).toMatchObject({ state: STATE, assignment_id: 42 });
  });

  it("creates new coursework from the coursework picker", async () => {
    let posted: unknown = null;
    stubApi({
      courses: {
        mode: "assignment",
        course: { id: 7, name: "Bio 101" },
        context: { id: "ctx-1", title: "Biology 101" },
        accept_lineitem: false,
      },
      assignments: {
        course: { id: 7, name: "Bio 101" },
        accept_lineitem: false,
        assignments: [],
      },
      onComplete: (body) => {
        posted = body;
      },
    });
    const submit = vi
      .spyOn(HTMLFormElement.prototype, "submit")
      .mockImplementation(() => {});
    const user = userEvent.setup();
    renderPage();

    await user.click(
      await screen.findByRole("button", { name: /Create new coursework/ }),
    );
    await user.type(screen.getByLabelText("New coursework name"), "Problem Set 1");
    await user.click(screen.getByRole("button", { name: "Create & link" }));

    expect(submit).toHaveBeenCalled();
    expect(posted).toMatchObject({
      state: STATE,
      new_assignment: { name: "Problem Set 1", points_possible: "100" },
    });
  });
});

describe("LtiDeepLinkPage document title (ADA-03)", () => {
  it("sets a generic deep-link title while mode is loading", async () => {
    stubCourses([]);
    renderPage();
    expect(document.title).toBe("CornMark — LTI deep link");
    expect(
      await screen.findByText(/don't instruct any CornMark courses/),
    ).toBeInTheDocument();
  });

  it("sets a course-mode title once courses load", async () => {
    stubCourses([]);
    renderPage();
    expect(
      await screen.findByText(/don't instruct any CornMark courses/),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(document.title).toBe("CornMark — Link a CornMark course"),
    );
  });

  it("sets an assignment-mode title once assignments load", async () => {
    stubApi({
      courses: {
        mode: "assignment",
        course: { id: 7, name: "Bio 101" },
        context: { id: "ctx-1", title: "Biology 101" },
        accept_lineitem: true,
      },
      assignments: {
        course: { id: 7, name: "Bio 101" },
        accept_lineitem: true,
        assignments: [{ id: 42, name: "Draft Quiz", points_possible: "20.00" }],
      },
    });
    renderPage();
    await screen.findByRole("button", { name: /Draft Quiz/ });
    await waitFor(() =>
      expect(document.title).toBe("CornMark — Link coursework"),
    );
  });

  it("keeps the generic title when state is missing", () => {
    stubCourses([]);
    renderPage("");
    expect(screen.getByRole("alert")).toHaveTextContent("Missing deep-link state");
    expect(document.title).toBe("CornMark — LTI deep link");
  });

  it("keeps the generic title when loading fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.startsWith("/api/v1/auth/csrf/")) {
          return jsonResponse({ csrf_token: "csrf" });
        }
        return jsonResponse(
          { code: "error", detail: "boom", request_id: "" },
          500,
        );
      }),
    );
    renderPage();
    await screen.findByRole("alert");
    expect(document.title).toBe("CornMark — LTI deep link");
  });
});
