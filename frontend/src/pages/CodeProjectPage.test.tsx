import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { CodeProject } from "../api/client";
import { CodeProjectPage } from "./CodeProjectPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function errorResponse(detail: string, status = 400, fieldErrors?: object): Response {
  return jsonResponse(
    { code: "validation_error", detail, field_errors: fieldErrors, request_id: "r1" },
    status,
  );
}

function makeProject(overrides: Partial<CodeProject> = {}): CodeProject {
  return {
    id: 2,
    assignment_id: 5,
    assignment_name: "Project 1",
    external_assignment_id: "ext-5",
    points_possible: "10.00",
    lms_linked: true,
    state: "draft",
    language: "python",
    open_at: null,
    due_at: null,
    attempt_limit: null,
    cooldown: null,
    required_packages: [],
    allow_student_dependencies: true,
    description: "",
    group_submissions: false,
    group_max_size: null,
    regrade_request_window_days: null,
    regrade_request_window_unlimited: false,
    allow_late_submissions: false,
    late_cutoff_at: null,
    late_penalty: { preset: "none" },
    late_acceptance_deadline: null,
    revision: 3,
    can_delete: true,
    delete_blocker: null,
    can_change_language: true,
    language_change_blocker: null,
    active_version: null,
    tests: [
      {
        id: 11,
        name: "unit",
        kind: "unit_test",
        points: "7.00",
        visibility: "hidden",
        timeout_seconds: 60,
        source: "def test_x(): pass",
        cases: [],
        target_function: "",
        revealed_fields: [],
        position: 0,
      },
    ],
    manual_criteria: [
      {
        id: 21,
        stable_key: "3f6b1c2e-0000-4000-8000-000000000001",
        name: "Style",
        max_points: "3.00",
        position: 0,
      },
    ],
    totals: {
      test_total: "7.00",
      criteria_total: "3.00",
      combined_total: "10.00",
      points_possible: "10.00",
      points_match: true,
      publish_blockers: [],
    },
    ...overrides,
  };
}

interface StubOptions {
  project?: CodeProject;
  versions?: unknown[];
  onRequest?: (url: string, init?: RequestInit) => Response | Promise<Response> | undefined;
}

function stubFetch(options: StubOptions = {}) {
  const project = options.project ?? makeProject();
  const versions = options.versions ?? [];
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    requests.push({
      url,
      method,
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    });
    const custom = options.onRequest?.(url, init);
    if (custom) return Promise.resolve(custom);
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/1/" && method === "GET") {
      return Promise.resolve(
        jsonResponse({
          id: "1",
          name: "Bio 101",
          role: "instructor",
          has_lms: true,
          lms_connection: null,
          lms_time_zone: null,
          last_sync_at: null,
          last_sync_error: "",
          last_roster_sync_at: null,
          sync_stale: false,
        }),
      );
    }
    if (url === "/api/v1/courses/1/code-projects/2/" && method === "GET") {
      return Promise.resolve(jsonResponse(project));
    }
    if (url === "/api/v1/courses/1/code-languages/" && method === "GET") {
      return Promise.resolve(
        jsonResponse([
          { name: "python", label: "Python", required_packages_placeholder: "" },
          { name: "java", label: "Java", required_packages_placeholder: "" },
        ]),
      );
    }
    if (url === "/api/v1/courses/1/code-projects/2/versions/" && method === "GET") {
      return Promise.resolve(jsonResponse(versions));
    }
    // Unhandled project mutations echo the current document.
    if (url.startsWith("/api/v1/courses/1/code-projects/2")) {
      return Promise.resolve(jsonResponse(project));
    }
    return Promise.resolve(errorResponse("not found", 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return { requests, project };
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/code-projects/2"]}>
      <Routes>
        <Route path="/courses/:courseId/code-projects/:projectId" element={<CodeProjectPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("CodeProjectPage", () => {
  it("enables publish when totals match", async () => {
    stubFetch({ versions: [{ id: 9, version: 1, published_at: "2025-01-01T00:00:00Z", published_by_email: "i@x.com", checksum: "abc" }] });
    renderPage();
    expect(await screen.findByRole("heading", { name: "Settings", level: 1 })).toBeInTheDocument();
    expect(
      screen.getByRole("link", {
        name: /Help: creating and configuring code projects/,
      }),
    ).toHaveAttribute("href", "/help/code-projects-staff#creating-and-settings");
    const publish = screen.getByRole("button", { name: /Publish version 2/ });
    expect(publish).toBeEnabled();
    // Draft state shown; version list rendered.
    expect(screen.getByText(/Draft — not accepting submissions/)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Submissions/ })).not.toBeInTheDocument();
    expect(screen.getByText("v1")).toBeInTheDocument();
  });

  it("renders snapshot loading as non-live standalone copy", async () => {
    stubFetch({
      versions: [
        {
          id: 9,
          version: 1,
          published_at: "2025-01-01T00:00:00Z",
          published_by_email: "i@x.com",
          checksum: "abc1234567890",
        },
      ],
      onRequest: (url) =>
        url === "/api/v1/courses/1/code-projects/2/versions/9/"
          ? new Promise<Response>(() => {})
          : undefined,
    });
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });

    fireEvent.click(screen.getByRole("button", { name: /v1/ }));
    const loading = screen.getByText("Loading snapshot…");
    expect(loading.tagName).toBe("P");
    expect(loading).not.toHaveAttribute("role");
  });

  it("disables publish when totals mismatch", async () => {
    const base = makeProject();
    const project = makeProject({
      totals: {
        ...base.totals,
        combined_total: "9.00",
        points_match: false,
        publish_blockers: [
          "combined points 9.00 do not match the LMS maximum 10.00",
        ],
      },
    });
    stubFetch({ project });
    renderPage();
    expect(
      await screen.findByRole("button", { name: /Publish version/ }),
    ).toBeDisabled();
  });

  it("runs the publish confirm flow", async () => {
    const { requests } = stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    fireEvent.click(screen.getByRole("button", { name: /Publish version 1/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm publish" }));
    await waitFor(() =>
      expect(
        requests.some((r) => r.url.endsWith("/publish/") && r.method === "POST"),
      ).toBe(true),
    );
  });


  it("runs the unpublish confirm flow", async () => {
    const { requests } = stubFetch({
      project: makeProject({
        state: "published",
        active_version: {
          id: 9,
          version: 1,
          published_at: "2025-01-01T00:00:00Z",
          published_by_email: "staff@example.com",
        },
      }),
    });
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    fireEvent.click(screen.getByRole("button", { name: "Unpublish" }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm unpublish" }));
    await waitFor(() => {
      const unpublish = requests.find(
        (r) => r.url.endsWith("/publish/") && r.method === "DELETE",
      );
      expect(unpublish?.body).toEqual({ expected_revision: 3 });
    });
  });

  it("saves the Markdown project description with the settings form", async () => {
    const { requests } = stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    const description = screen.getByRole("textbox", {
      name: "Description (Markdown, shown to students)",
    });
    expect(description).toHaveAttribute("id", "ps-description");
    expect(description).toHaveAttribute(
      "aria-describedby",
      "ps-description-markdown-hint",
    );
    expect(screen.getByRole("button", { name: "Code block" })).toBeInTheDocument();
    fireEvent.change(description, {
      target: { value: "# Brief\n\nImplement `fizzbuzz`." },
    });
    fireEvent.submit(description.closest("form") as HTMLFormElement);
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/code-projects/2/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({
        description: "# Brief\n\nImplement `fizzbuzz`.",
        expected_revision: 3,
      });
    });
    expect(await screen.findByText("Settings saved.")).toBeInTheDocument();
    fireEvent.change(description, { target: { value: "Revised brief" } });
    expect(screen.queryByText("Settings saved.")).not.toBeInTheDocument();
  });

  it("edits max points for an unlinked project", async () => {
    const { requests } = stubFetch({ project: makeProject({ lms_linked: false }) });
    renderPage();

    const input = await screen.findByLabelText("Max points");
    expect(input).not.toHaveAttribute("readonly");
    fireEvent.change(input, { target: { value: "12.50" } });
    fireEvent.submit(document.getElementById("ps-description")!.closest("form")!);

    await waitFor(() => {
      const patch = requests.find(
        (r) => r.url === "/api/v1/courses/1/code-projects/2/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({ points_possible: "12.50" });
    });
  });

  it("rejects invalid unlinked max points accessibly before saving", async () => {
    const { requests } = stubFetch({ project: makeProject({ lms_linked: false }) });
    renderPage();

    const input = await screen.findByLabelText("Max points");
    fireEvent.change(input, { target: { value: "1.234" } });
    fireEvent.submit(document.getElementById("ps-description")!.closest("form")!);

    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAttribute(
      "aria-describedby",
      "ps-points-possible-help ps-points-possible-error",
    );
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Enter a positive number up to 999999.99 with at most two decimals.",
    );
    expect(
      requests.some(
        (r) => r.url === "/api/v1/courses/1/code-projects/2/" && r.method === "PATCH",
      ),
    ).toBe(false);
  });

  it("keeps max points read-only for a linked project", async () => {
    const { requests } = stubFetch();
    renderPage();

    const input = await screen.findByLabelText("LMS max points");
    expect(input).toHaveAttribute("readonly");
    fireEvent.submit(document.getElementById("ps-description")!.closest("form")!);

    await waitFor(() => {
      const patch = requests.find(
        (r) => r.url === "/api/v1/courses/1/code-projects/2/" && r.method === "PATCH",
      );
      expect(patch?.body as Record<string, unknown>).not.toHaveProperty("points_possible");
    });
  });

  it("requires a max group size when enabling group submissions", async () => {
    const { requests } = stubFetch({
      project: makeProject({ group_submissions: true, group_max_size: null }),
    });
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    fireEvent.submit(document.getElementById("ps-description")!.closest("form")!);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Enter a whole-number maximum group size of at least 2.",
    );
    const maxGroupSize = screen.getByLabelText("Max group size");
    expect(maxGroupSize).toHaveAttribute("aria-invalid", "true");
    expect(maxGroupSize).toHaveAccessibleDescription(/maximum group size/);
    expect(
      requests.some((r) => r.method === "PATCH"),
    ).toBe(false);
    // Supplying a size submits both fields.
    fireEvent.change(document.getElementById("ps-group-max")!, {
      target: { value: "4" },
    });
    fireEvent.submit(document.getElementById("ps-description")!.closest("form")!);
    await waitFor(() => {
      const patch = requests.find((r) => r.method === "PATCH");
      expect(patch?.body).toMatchObject({
        group_submissions: true,
        group_max_size: 4,
      });
    });
  });

  it("saves the student-dependencies toggle", async () => {
    const { requests } = stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    fireEvent.click(screen.getByLabelText("Allow students to add dependencies"));
    fireEvent.submit(document.getElementById("ps-description")!.closest("form")!);
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/code-projects/2/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({ allow_student_dependencies: false });
    });
  });

  it("warns before a language change deletes tests, then confirms", async () => {
    const { requests } = stubFetch({
      project: makeProject({ required_packages: ["numpy>=1.0"] }),
    });
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    // Picking a new language clears the old manifest so the save can't
    // fail validation against the new language's dependency policy.
    fireEvent.change(document.getElementById("ps-packages")!, {
      target: { value: "requests==2.0" },
    });
    fireEvent.change(document.getElementById("ps-language")!, {
      target: { value: "java" },
    });
    expect(document.getElementById("ps-packages")).toHaveValue("");
    fireEvent.submit(document.getElementById("ps-description")!.closest("form")!);
    // First submit only arms the warning — no PATCH yet.
    expect(
      await screen.findByText(/will delete all 1 project test/),
    ).toBeInTheDocument();
    expect(requests.some((r) => r.method === "PATCH")).toBe(false);
    fireEvent.click(
      screen.getByRole("button", { name: "Change language and delete tests" }),
    );
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/code-projects/2/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({
        language: "java",
        confirm_language_change: true,
        expected_revision: 3,
      });
    });
  });

  it("sends a language change without confirmation when no tests exist", async () => {
    const { requests } = stubFetch({ project: makeProject({ tests: [] }) });
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    fireEvent.change(document.getElementById("ps-language")!, {
      target: { value: "java" },
    });
    fireEvent.submit(document.getElementById("ps-description")!.closest("form")!);
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/code-projects/2/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({ language: "java" });
    });
    expect(screen.queryByText(/will delete all/)).not.toBeInTheDocument();
  });

  it("disables the language select when submissions exist", async () => {
    stubFetch({
      project: makeProject({
        can_change_language: false,
        language_change_blocker:
          "The language cannot be changed after submissions exist.",
      }),
    });
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    expect(document.getElementById("ps-language")).toBeDisabled();
    expect(
      screen.getByText("The language cannot be changed after submissions exist."),
    ).toBeInTheDocument();
  });

  it("disables the delete button and shows the reason when blocked", async () => {
    stubFetch({
      project: makeProject({
        can_delete: false,
        delete_blocker: "Projects with submissions cannot be deleted.",
      }),
    });
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    expect(screen.getByRole("button", { name: "Delete project" })).toBeDisabled();
    expect(
      screen.getByText("Projects with submissions cannot be deleted."),
    ).toBeInTheDocument();
    expect(screen.getByText("Danger zone")).toBeInTheDocument();
  });

  it("shows the delete button and confirms deletion when allowed", async () => {
    const { requests } = stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    fireEvent.click(screen.getByRole("button", { name: "Delete project" }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm delete" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/code-projects/2/" &&
            r.method === "DELETE",
        ),
      ).toBe(true),
    );
  });
});
