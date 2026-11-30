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
    revision: 3,
    can_delete: true,
    delete_blocker: null,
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
  onRequest?: (url: string, init?: RequestInit) => Response | undefined;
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
  it("renders tests, criteria, totals, and enables publish when totals match", async () => {
    stubFetch({ versions: [{ id: 9, version: 1, published_at: "2025-01-01T00:00:00Z", published_by_email: "i@x.com", checksum: "abc" }] });
    renderPage();
    expect(await screen.findByText("unit")).toBeInTheDocument();
    expect(screen.getByText("Style")).toBeInTheDocument();
    expect(screen.getByText("Combined total matches the Canvas maximum.")).toBeInTheDocument();
    const publish = screen.getByRole("button", { name: /Publish version 2/ });
    expect(publish).toBeEnabled();
    // Draft state shown; version list rendered.
    expect(screen.getByText(/Draft — not accepting submissions/)).toBeInTheDocument();
    expect(screen.getByText("v1")).toBeInTheDocument();
  });

  it("disables publish and lists blockers when totals mismatch", async () => {
    const base = makeProject();
    const project = makeProject({
      totals: {
        ...base.totals,
        combined_total: "9.00",
        points_match: false,
        publish_blockers: [
          "combined points 9.00 do not match the Canvas maximum 10.00",
        ],
      },
    });
    stubFetch({ project });
    renderPage();
    expect(await screen.findByText(/does not match the Canvas maximum/)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Publish version/ }),
    ).toBeDisabled();
    expect(screen.getByText(/combined points 9.00/)).toBeInTheDocument();
  });

  it("adds a manual criterion and preserves input on server error", async () => {
    let fail = true;
    const { requests } = stubFetch({
      onRequest: (url, init) => {
        if (url.endsWith("/criteria/") && init?.method === "POST") {
          if (fail) return errorResponse("max_points: Must be greater than zero.", 400, {
            max_points: ["Must be greater than zero."],
          });
          const project = makeProject();
          project.manual_criteria.push({
            id: 22,
            stable_key: "3f6b1c2e-0000-4000-8000-000000000002",
            name: "New crit",
            max_points: "2.00",
            position: 1,
          });
          return jsonResponse(
            { ...project, manual_criteria: project.manual_criteria, revision: 4 },
            201,
          );
        }
        return undefined;
      },
    });
    renderPage();
    await screen.findByText("Style");
    fireEvent.change(screen.getByLabelText("Name", { selector: "#mc-new-name" }), {
      target: { value: "Keep me" },
    });
    fireEvent.change(document.getElementById("mc-new-max")!, { target: { value: "2.00" } });
    fireEvent.click(screen.getByRole("button", { name: "Add criterion" }));
    // Error surfaces and typed input is preserved.
    expect(await screen.findByRole("alert")).toHaveTextContent("Must be greater than zero");
    expect(document.getElementById("mc-new-name")).toHaveValue("Keep me");
    expect(requests.some((r) => r.url.endsWith("/criteria/") && r.method === "POST")).toBe(true);

    fail = false;
    fireEvent.change(document.getElementById("mc-new-name")!, { target: { value: "New crit" } });
    fireEvent.click(screen.getByRole("button", { name: "Add criterion" }));
    expect(await screen.findByText("New crit")).toBeInTheDocument();
  });

  it("runs the publish confirm flow", async () => {
    const { requests } = stubFetch();
    renderPage();
    await screen.findByText("unit");
    fireEvent.click(screen.getByRole("button", { name: /Publish version 1/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm publish" }));
    await waitFor(() =>
      expect(
        requests.some((r) => r.url.endsWith("/publish/") && r.method === "POST"),
      ).toBe(true),
    );
  });

  it.each([
    {
      language: "python",
      placeholder: "def test_add():\n    assert add(1, 2) == 3",
    },
    {
      language: "java",
      placeholder:
        "import static org.junit.jupiter.api.Assertions.assertEquals;\n\nimport org.junit.jupiter.api.Test;\n\npublic class CalculatorTest {\n    @Test\n    public void adds() {\n        assertEquals(3, Calculator.add(1, 2));\n    }\n}",
    },
  ])(
    "shows the $language unit-test source placeholder",
    async ({ language, placeholder }) => {
      stubFetch({ project: makeProject({ language }) });
      renderPage();
      await screen.findByText("unit");
      fireEvent.click(screen.getByRole("button", { name: "Add test" }));
      const source = screen.getByLabelText(
        /Unit-test source/,
      ) as HTMLTextAreaElement;
      expect(source.placeholder).toBe(placeholder);
    },
  );

  it("creates a function test with literal and matcher cases", async () => {
    const { requests } = stubFetch({
      onRequest: (url, init) => {
        if (url.endsWith("/tests/") && init?.method === "POST") {
          const project = makeProject();
          project.tests.push({
            id: 12,
            name: "fn",
            kind: "function",
            points: "3.00",
            visibility: "hidden",
            timeout_seconds: 60,
            source: "",
            cases: [],
            target_function: "add",
            revealed_fields: [],
            position: 1,
          });
          return jsonResponse(project, 201);
        }
        return undefined;
      },
    });
    renderPage();
    await screen.findByText("unit");
    fireEvent.click(screen.getByRole("button", { name: "Add test" }));
    fireEvent.change(screen.getByLabelText("Name", { selector: "#pt-name" }), {
      target: { value: "fn" },
    });
    fireEvent.change(screen.getByLabelText("Kind", { selector: "#pt-kind" }), {
      target: { value: "function" },
    });
    fireEvent.change(screen.getByLabelText("Points", { selector: "#pt-points" }), {
      target: { value: "3.00" },
    });
    fireEvent.change(screen.getByLabelText("Target function", { selector: "#pt-target" }), {
      target: { value: "add" },
    });
    // One function case with a literal argument and matcher expectation.
    fireEvent.click(screen.getByRole("button", { name: "Add argument" }));
    fireEvent.change(screen.getByLabelText("Argument 1", { selector: "#case-0-arg-0" }), {
      target: { value: "1" },
    });
    fireEvent.click(screen.getByRole("radio", { name: /Matcher expression/ }));
    fireEvent.change(screen.getByLabelText("Matcher expression", { selector: "#case-0-matcher" }), {
      target: { value: "re.match(r'[0-9]+', $result)" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add test" }));
    await waitFor(() =>
      expect(
        requests.some((r) => r.url.endsWith("/tests/") && r.method === "POST"),
      ).toBe(true),
    );
    const post = requests.find((r) => r.url.endsWith("/tests/") && r.method === "POST");
    expect(post?.body).toMatchObject({
      name: "fn",
      kind: "function",
      points: "3.00",
      target_function: "add",
      cases: [
        {
          arguments: [1],
          expected: { matcher: "re.match(r'[0-9]+', $result)" },
        },
      ],
    });
  });

  it("saves the Markdown project description with the settings form", async () => {
    const { requests } = stubFetch();
    renderPage();
    await screen.findByText("unit");
    const description = document.getElementById(
      "ps-description",
    ) as HTMLTextAreaElement;
    expect(description).not.toBeNull();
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
  });

  it("requires a max group size when enabling group submissions", async () => {
    const { requests } = stubFetch({
      project: makeProject({ group_submissions: true, group_max_size: null }),
    });
    renderPage();
    await screen.findByText("unit");
    fireEvent.submit(document.getElementById("ps-description")!.closest("form")!);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Group max size is required",
    );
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
    await screen.findByText("unit");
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

  it("disables the delete button and shows the reason when blocked", async () => {
    stubFetch({
      project: makeProject({
        can_delete: false,
        delete_blocker: "Projects with submissions cannot be deleted.",
      }),
    });
    renderPage();
    await screen.findByText("unit");
    expect(screen.getByRole("button", { name: "Delete project" })).toBeDisabled();
    expect(
      screen.getByText("Projects with submissions cannot be deleted."),
    ).toBeInTheDocument();
    expect(screen.getByText("Danger zone")).toBeInTheDocument();
  });

  it("shows the delete button and confirms deletion when allowed", async () => {
    const { requests } = stubFetch();
    renderPage();
    await screen.findByText("unit");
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
