import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CoursePackageExportDialog, CoursePackageImportDialog } from "./CoursePackageDialogs";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function job(status = "pending") {
  return {
    id: "11",
    kind: "assessment_packages.export",
    status,
    total_items: 1,
    completed_items: 0,
    error: "",
    created_at: "2026-01-01T00:00:00Z",
    started_at: null,
    finished_at: null,
  };
}

function artifact(overrides: Record<string, unknown> = {}) {
  return {
    id: 9,
    kind: "import",
    filename: "assessments.cornmark.zip",
    size_bytes: 100,
    sha256: "abc",
    include_settings: true,
    summary: {
      includes_settings: true,
      has_teaching_defaults: true,
      assessments: [
        {
          key: "a1",
          kind: "quiz",
          kind_label: "Quiz",
          name: "Quiz one",
          points_possible: "10.00",
          asset_count: 0,
          counts: { questions: 2, images: 0 },
        },
      ],
    },
    expires_at: "2026-01-01T04:00:00Z",
    created_at: "2026-01-01T00:00:00Z",
    job: null,
    download_ready: false,
    import_results: [],
    ...overrides,
  };
}

const assignments = {
  results: [
    {
      id: "7",
      name: "Quiz one",
      points_possible: "10.00",
      published: true,
      external_assignment_id: "ext-7",
      unlock_at: null,
      due_at: null,
      has_template: false,
      has_batches: false,
      has_confirmed_matches: false,
      has_outline: false,
      has_grades: false,
      has_code_project: false,
      has_pdf_assignment: false,
      has_quiz: false,
    },
  ],
  next: null,
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("CoursePackageExportDialog", () => {
  it("lists all exportable assessments selected by default and submits the chosen subset", async () => {
    const requests: { url: string; method: string; body?: string }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        requests.push({ url, method, body: typeof init?.body === "string" ? init.body : undefined });
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "csrf" }));
        if (url === "/api/v1/courses/1/assessment-packages/exportable/") {
          return Promise.resolve(jsonResponse([
            { kind: "quiz", id: 3, assignment_id: 7, name: "Quiz one", points_possible: "10.00" },
            { kind: "code_project", id: 4, assignment_id: 8, name: "Project", points_possible: "20.00" },
          ]));
        }
        if (url === "/api/v1/courses/1/assessment-packages/exports/" && method === "POST") {
          return Promise.resolve(jsonResponse({
            artifact: artifact({ kind: "export", job: job() }),
            job: job(),
          }, 202));
        }
        return Promise.resolve(jsonResponse({ detail: "not found" }, 404));
      }),
    );

    render(<CoursePackageExportDialog courseId="1" onClose={() => undefined} />);

    expect(await screen.findByRole("checkbox", { name: "Export Quiz one" })).toBeChecked();
    const project = screen.getByRole("checkbox", { name: "Export Project" });
    expect(project).toBeChecked();
    fireEvent.click(project);
    fireEvent.click(screen.getByRole("button", { name: "Export package" }));

    await waitFor(() => {
      expect(requests.some((r) => r.url.endsWith("/exports/") && r.method === "POST")).toBe(true);
    });
    const post = requests.find((r) => r.url.endsWith("/exports/") && r.method === "POST");
    expect(JSON.parse(post?.body ?? "{}")).toEqual({
      assessments: [{ kind: "quiz", id: 3 }],
      include_settings: true,
    });
    expect(await screen.findByText(/Preparing package/)).toBeInTheDocument();
  });
});

describe("CoursePackageImportDialog", () => {
  it("inspects a package, preselects an exact clean target, and starts the import", async () => {
    const requests: { url: string; method: string; body?: string | FormData }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        requests.push({ url, method, body: init?.body instanceof FormData ? init.body : typeof init?.body === "string" ? init.body : undefined });
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "csrf" }));
        if (url === "/api/v1/courses/1/assignments/") return Promise.resolve(jsonResponse(assignments));
        if (url === "/api/v1/courses/1/assessment-packages/imports/" && method === "POST") {
          return Promise.resolve(jsonResponse(artifact(), 201));
        }
        if (url === "/api/v1/courses/1/assessment-packages/imports/9/start/" && method === "POST") {
          return Promise.resolve(jsonResponse(artifact({
            job: { ...job("running"), kind: "assessment_packages.import" },
            import_results: [{
              assessment_key: "a1",
              assessment_kind: "quiz",
              assessment_name: "Quiz one",
              target_assignment: 7,
              status: "pending",
              error: "",
              created_object_id: null,
            }],
          }), 202));
        }
        return Promise.resolve(jsonResponse({ detail: "not found" }, 404));
      }),
    );

    render(
      <CoursePackageImportDialog
        courseId="1"
        canCreateNew={false}
        onClose={() => undefined}
        onComplete={() => undefined}
      />,
    );

    const input = await screen.findByLabelText("CornMark package file");
    const file = new File(["zip"], "assessments.cornmark.zip", { type: "application/zip" });
    fireEvent.change(input, { target: { files: [file] } });
    const form = screen.getByRole("button", { name: "Inspect package" }).closest("form");
    expect(form).not.toBeNull();
    fireEvent.submit(form as HTMLFormElement);

    expect(await screen.findByText("Quiz one")).toBeInTheDocument();
    expect(screen.getByText(/2 questions/)).toBeInTheDocument();
    const target = screen.getByLabelText("Target assignment for Quiz one") as HTMLSelectElement;
    expect(target.value).toBe("7");
    fireEvent.click(screen.getByRole("button", { name: "Import selected" }));

    await waitFor(() => {
      expect(requests.some((r) => r.url.endsWith("/imports/9/start/") && r.method === "POST")).toBe(true);
    });
    const start = requests.find((r) => r.url.endsWith("/imports/9/start/") && r.method === "POST");
    expect(JSON.parse(typeof start?.body === "string" ? start.body : "{}")).toEqual({
      selections: [{ assessment_key: "a1", target_assignment_id: 7 }],
      apply_teaching_defaults: false,
    });
    expect(await screen.findByText(/Importing/)).toBeInTheDocument();
  });

  it("disables the teaching-defaults checkbox for non-instructor targets", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "csrf" }));
        if (url === "/api/v1/courses/1/assignments/") return Promise.resolve(jsonResponse(assignments));
        if (url === "/api/v1/courses/1/assessment-packages/imports/" && method === "POST") {
          return Promise.resolve(jsonResponse(artifact(), 201));
        }
        return Promise.resolve(jsonResponse({ detail: "not found" }, 404));
      }),
    );

    render(
      <CoursePackageImportDialog
        courseId="1"
        canCreateNew={false}
        canApplyTeachingDefaults={false}
        onClose={() => undefined}
        onComplete={() => undefined}
      />,
    );

    const input = await screen.findByLabelText("CornMark package file");
    const file = new File(["zip"], "assessments.cornmark.zip", { type: "application/zip" });
    fireEvent.change(input, { target: { files: [file] } });
    const form = screen.getByRole("button", { name: "Inspect package" }).closest("form");
    fireEvent.submit(form as HTMLFormElement);

    const checkbox = await screen.findByRole("checkbox", {
      name: /Apply exported teaching defaults/,
    });
    expect(checkbox).toBeDisabled();
    expect(screen.getByText(/Only instructors in the target course/)).toBeInTheDocument();
  });
});

describe("CoursePackageImportDialog scroll regions", () => {
  it("renders the mapping table inside a labelled keyboard-scroll region", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "csrf" }));
        if (url === "/api/v1/courses/1/assignments/") return Promise.resolve(jsonResponse(assignments));
        if (url === "/api/v1/courses/1/assessment-packages/imports/" && method === "POST") {
          return Promise.resolve(jsonResponse(artifact(), 201));
        }
        return Promise.resolve(jsonResponse({ detail: "not found" }, 404));
      }),
    );

    render(
      <CoursePackageImportDialog
        courseId="1"
        canCreateNew={false}
        canApplyTeachingDefaults
        onClose={() => undefined}
        onComplete={() => undefined}
      />,
    );

    const input = await screen.findByLabelText("CornMark package file");
    const file = new File(["zip"], "assessments.cornmark.zip", { type: "application/zip" });
    fireEvent.change(input, { target: { files: [file] } });
    const form = screen.getByRole("button", { name: "Inspect package" }).closest("form");
    fireEvent.submit(form as HTMLFormElement);

    await screen.findByText("Quiz one");
    expect(
      screen.getByRole("region", { name: "Package assessments and target assignments" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("checkbox", { name: /Apply exported teaching defaults/ }),
    ).toBeEnabled();
  });
});
