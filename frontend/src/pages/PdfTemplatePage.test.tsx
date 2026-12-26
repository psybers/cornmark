import type { ReactNode } from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PdfTemplatePage } from "./PdfTemplatePage";

// react-pdf/pdf.js cannot run in jsdom (same convention as the other
// page tests).
vi.mock("react-pdf", () => ({
  pdfjs: { GlobalWorkerOptions: { workerSrc: "" } },
  Document: ({ children }: { children: ReactNode }) => (
    <div data-testid="pdf-document">{children}</div>
  ),
  Page: () => <div data-testid="pdf-page" />,
}));

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function errResponse(status: number): Response {
  return jsonResponse({ code: "err", detail: "err", request_id: "" }, status);
}

const COURSE = {
  id: "c1",
  name: "Bio 101",
  role: "instructor",
  has_lms: false,
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: null,
  sync_stale: false,
  lms_time_zone: null,
};

const PDF_ASSIGNMENT = {
  id: 7,
  assignment_id: 5,
  assignment_name: "Worksheet 1",
  points_possible: "10.00",
  state: "draft",
  submission_format: "fixed",
  group_submissions: false,
  description: "",
  revision: 1,
  can_unpublish: true,
};

const REVISION = {
  id: 30,
  revision: 1,
  page_count: 2,
  page_dimensions: [[612, 792], [612, 792]],
  regions: [
    { kind: "question", page: 0, rect: [0.1, 0.2, 0.5, 0.3], question_id: 21 },
  ],
  settings: { rotation_degrees: 0 },
  processing_version: "test",
  created_at: "2026-01-01T00:00:00Z",
};

const TEMPLATE = {
  id: 3,
  pdf_id: 7,
  assignment_id: 5,
  current_revision: REVISION,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

const OUTLINE = {
  questions: [
    { id: 21, title: "Problem 1", parent_id: null, position: 0, points: "10.00" },
  ],
};

function stubApi({
  template = TEMPLATE as unknown,
  pdf = PDF_ASSIGNMENT,
}: {
  template?: unknown;
  pdf?: unknown;
} = {}) {
  const requests: { url: string; method: string; form?: FormData }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      requests.push({
        url,
        method,
        form: init?.body instanceof FormData ? init.body : undefined,
      });
      if (url === "/api/v1/auth/csrf/") {
        return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
      }
      if (url === "/api/v1/courses/c1/") {
        return Promise.resolve(jsonResponse(COURSE));
      }
      if (url === "/api/v1/courses/c1/pdf-assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse([{ id: 7, assignment_id: 5 }]));
    }
    if (url === "/api/v1/courses/c1/pdf-assignments/7/") {
        return Promise.resolve(jsonResponse(pdf));
      }
      if (url === "/api/v1/courses/c1/pdf-assignments/7/template/") {
        if (method === "POST") {
          return Promise.resolve(jsonResponse(TEMPLATE, 201));
        }
        return Promise.resolve(
          template === null ? errResponse(404) : jsonResponse(template),
        );
      }
      if (url === "/api/v1/courses/c1/pdf-assignments/7/template/revisions/30/") {
        return Promise.resolve(jsonResponse({ ...REVISION, revision: 2 }, 201));
      }
      if (url === "/api/v1/courses/c1/assignments/5/outline/") {
        return Promise.resolve(jsonResponse(OUTLINE));
      }
      return Promise.resolve(errResponse(404));
    }),
  );
  return requests;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/courses/c1/assignments/5/template"]}>
      <Routes>
        <Route
          path="/courses/:courseId/assignments/:assignmentId/template"
          element={<PdfTemplatePage />}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("PdfTemplatePage", () => {
  it("offers the upload panel when no template is configured", async () => {
    const requests = stubApi({ template: null });
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Upload blank template" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: fixed-length assignment templates/ }),
    ).toHaveAttribute("href", "/help/pdf-template-outline#fixed-length-templates");
    const input = screen.getByLabelText("Blank template PDF");
    await userEvent.upload(
      input,
      new File(["%PDF-1.4 fake"], "template.pdf", { type: "application/pdf" }),
    );
    await userEvent.click(screen.getByRole("button", { name: "Upload template" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/c1/pdf-assignments/7/template/" &&
            r.method === "POST" &&
            r.form?.get("file") instanceof File,
        ),
      ).toBe(true),
    );
  });

  it("exposes the template viewer as a named scroll region with dynamic focus (A11Y-20)", async () => {
    stubApi();
    renderPage();
    const region = await screen.findByTestId("template-page-viewer");
    expect(region).toHaveAttribute("role", "region");
    expect(region).toHaveAttribute("aria-label", "Template page viewer");
    // jsdom reports zero layout dimensions, so nothing overflows and the
    // viewer correctly stays out of the tab order — dynamic overflow-based
    // focus rather than a permanent tab stop.
    await waitFor(() => expect(region).not.toHaveAttribute("tabindex"));
  });

  it("renders regions and saves them as a new revision", async () => {
    const requests = stubApi();
    renderPage();
    // Revision summary + the existing question region.
    expect(await screen.findByText(/Revision 1 · 2 pages/)).toBeInTheDocument();
    expect(await screen.findByText(/Problem 1 · page 1/)).toBeInTheDocument();
    // Template download link points at the staff file endpoint.
    expect(
      screen.getByRole("link", { name: "Download template PDF" }),
    ).toHaveAttribute(
      "href",
      "/api/v1/courses/c1/pdf-assignments/7/template/file/",
    );
    // Page renders come from the per-revision render endpoint.
    expect(
      screen.getByAltText(/^Template page 1 of 2/),
    ).toHaveAttribute(
      "src",
      "/api/v1/courses/c1/pdf-assignments/7/template/revisions/30/pages/0/render/",
    );
    // The overlay itself is lightly shaded and carries the question's
    // concise visible label.
    const box = screen.getByRole("group", { name: /^Question Problem 1 region on page 1,/ });
    expect(box).toHaveClass("bg-sky-300/20");
    expect(within(box).getByText("Problem 1")).toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", { name: "Save as new revision" }),
    );
    await waitFor(() => {
      const put = requests.find(
        (r) =>
          r.url === "/api/v1/courses/c1/pdf-assignments/7/template/revisions/30/" &&
          r.method === "PUT",
      );
      expect(put).toBeDefined();
      const regions = JSON.parse(String(put?.form?.get("regions")));
      expect(regions).toHaveLength(1);
      expect(regions[0].kind).toBe("question");
      expect(regions[0].question_id).toBe(21);
    });
  });

  it("explains that templates do not apply to variable-length assignments", async () => {
    stubApi({ pdf: { ...PDF_ASSIGNMENT, submission_format: "variable" } });
    renderPage();
    expect(
      await screen.findByText("Not a fixed-length assignment"),
    ).toBeInTheDocument();
  });

  it("creates, moves, resizes, and deletes a region with the keyboard only (A11Y-03)", async () => {
    const user = userEvent.setup();
    stubApi();
    renderPage();
    await screen.findByAltText(/^Template page 1 of 2/);
    // Visible instructions present.
    expect(screen.getByText(/Keyboard: Tab to a region/)).toBeInTheDocument();
    // The existing region is focusable with a coordinate-bearing name.
    const box = screen.getByRole("group", { name: /^Question .+ region on page 1, x 0\.100/ });
    expect(box).toHaveAttribute("aria-roledescription", "editable region");
    box.focus();
    await user.keyboard("{ArrowRight}");
    expect(
      screen.getByRole("group", { name: /^Question .+ region on page 1, x 0\.105/ }),
    ).toBeInTheDocument();
    await user.keyboard("{Shift>}{ArrowDown}{/Shift}");
    // Move/resize announcements are debounced to the settled geometry,
    // so the announcement arrives shortly after the input settles.
    expect(await screen.findByText(/resized — /)).toBeInTheDocument();
    // Keyboard-only creation through the Add region button.
    await user.click(screen.getByRole("button", { name: "Add region" }));
    const created = screen.getByRole("group", { name: /x 0\.080, y 0\.080/ });
    expect(created).toHaveFocus();
    expect(screen.getByText(/created — /)).toBeInTheDocument();
    // Delete the focused region with the keyboard.
    await user.keyboard("{Delete}");
    expect(screen.queryByRole("group", { name: /x 0\.080, y 0\.080/ })).not.toBeInTheDocument();
    expect(screen.getByText(/removed\./)).toBeInTheDocument();
  });
});
