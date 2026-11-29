import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { PdfAssignmentPage } from "./PdfAssignmentPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const COURSE = {
  id: "1",
  name: "Bio 101",
  role: "instructor",
  has_lms: true,
  lms_connection: null,
  lms_time_zone: "America/Denver",
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: null,
  sync_stale: false,
};

const PDF = {
  id: 7,
  assignment_id: 5,
  assignment_name: "Lab report",
  external_assignment_id: "ext-5",
  points_possible: "25.00",
  canvas_open_at: "2026-02-01T10:00:00Z",
  canvas_due_at: "2026-02-10T23:59:00Z",
  open_at: null,
  due_at: "2026-02-12T05:00:00Z",
  effective_open_at: "2026-02-01T10:00:00Z",
  effective_due_at: "2026-02-12T05:00:00Z",
  group_submissions: true,
  group_max_size: 3,
  description: "Upload your lab report PDF.",
  revision: 2,
  can_delete: true,
};

const GROUPS_DOC = {
  groups: [
    {
      id: 11,
      members: [
        { enrollment_id: 21, name: "Alex Doe" },
        { enrollment_id: 22, name: "Sam Roe" },
      ],
    },
  ],
  students: [
    { enrollment_id: 21, name: "Alex Doe", group_id: 11 },
    { enrollment_id: 22, name: "Sam Roe", group_id: 11 },
    { enrollment_id: 23, name: "Pat Lee", group_id: null },
  ],
};

function stubFetch(pdf: unknown = PDF, groups: unknown = GROUPS_DOC) {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const parsed =
      init?.body && typeof init.body === "string" ? JSON.parse(init.body) : undefined;
    requests.push({ url, method, body: parsed });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "tok" }));
    }
    if (url === "/api/v1/courses/1/" && method === "GET") {
      return Promise.resolve(jsonResponse(COURSE));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/" && method === "GET") {
      return Promise.resolve(jsonResponse(pdf));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/" && method === "PATCH") {
      return Promise.resolve(
        jsonResponse({ ...(pdf as object), ...(parsed as object), revision: 3 }),
      );
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/" && method === "DELETE") {
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/groups/" && method === "GET") {
      return Promise.resolve(jsonResponse(groups));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/pdf-assignments/7"]}>
      <Routes>
        <Route
          path="/courses/:courseId/pdf-assignments/:pdfId"
          element={<PdfAssignmentPage />}
        />
        <Route
          path="/courses/:courseId/pdf-assignments"
          element={<div>PDF assignments list</div>}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("PdfAssignmentPage", () => {
  it("shows assignment details, section links, and the groups panel", async () => {
    stubFetch();
    renderPage();
    expect(await screen.findByText("Lab report")).toBeInTheDocument();
    expect(screen.getByText("25.00 pts")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Outline & rubric →" })).toHaveAttribute(
      "href",
      "/courses/1/pdf-assignments/7/outline",
    );
    expect(screen.getByRole("link", { name: "Submissions →" })).toHaveAttribute(
      "href",
      "/courses/1/pdf-assignments/7/submissions",
    );
    // Groups panel loads the staff groups document.
    expect(await screen.findByText("Group #11")).toBeInTheDocument();
    expect(screen.getByText("Pat Lee")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Assignments" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("saves settings with the expected revision", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Lab report");
    fireEvent.change(screen.getByLabelText(/Due at/), {
      target: { value: "2026-02-13T10:00" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/pdf-assignments/7/" && r.method === "PATCH",
        ),
      ).toBe(true),
    );
    const patch = requests.find((r) => r.method === "PATCH");
    expect(patch?.body).toMatchObject({
      group_submissions: true,
      group_max_size: 3,
      expected_revision: 2,
    });
    // due_at override is parsed in the course timezone (America/Denver, MST = UTC-7).
    expect((patch?.body as { due_at: string }).due_at).toBe("2026-02-13T17:00:00.000Z");
    expect(await screen.findByText("Settings saved.")).toBeInTheDocument();
  });

  it("hides the groups panel when group submissions are off", async () => {
    stubFetch({ ...PDF, group_submissions: false }, { groups: [], students: [] });
    renderPage();
    await screen.findByText("Lab report");
    expect(screen.queryByRole("heading", { name: "Groups" })).not.toBeInTheDocument();
  });

  it("deletes the assignment after confirmation", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Lab report");
    fireEvent.click(screen.getByRole("button", { name: "Delete assignment" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/pdf-assignments/7/" && r.method === "DELETE",
        ),
      ).toBe(true),
    );
    expect(await screen.findByText("PDF assignments list")).toBeInTheDocument();
  });
});
