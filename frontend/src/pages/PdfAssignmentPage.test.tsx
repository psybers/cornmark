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
  lms_linked: true,
  lms_open_at: "2026-02-01T10:00:00Z",
  lms_due_at: "2026-02-10T23:59:00Z",
  open_at: null,
  due_at: "2026-02-12T05:00:00Z",
  effective_open_at: "2026-02-01T10:00:00Z",
  effective_due_at: "2026-02-12T05:00:00Z",
  group_submissions: true,
  group_max_size: 3,
  description: "Upload your lab report PDF.",
  regrade_request_window_days: null,
  regrade_request_window_unlimited: false,
  allow_late_submissions: false,
  late_cutoff_at: null,
  late_penalty: { preset: "none" },
  late_acceptance_deadline: null,
  state: "published",
  revision: 2,
  can_delete: true,
  can_unpublish: true,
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

function stubFetch(
  pdf: unknown = PDF,
  groups: unknown = GROUPS_DOC,
  opts: {
    patchStatus?: number;
    patchBody?: unknown;
    deferTemplate?: boolean;
    unpublishStatus?: number;
    unpublishBody?: unknown;
    refreshedPdf?: unknown;
  } = {},
) {
  const requests: { url: string; method: string; body: unknown }[] = [];
  let unpublishFailed = false;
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
    if (url === "/api/v1/courses/1/pdf-assignments/" && method === "GET") {
      return Promise.resolve(jsonResponse([{ id: 7, assignment_id: 5 }]));
    }
    if (url === "/api/v1/courses/1/assignments/5/grading-setup-edit-policy/") {
      return Promise.resolve(
        jsonResponse({
          grading_setup_edit_policy: null,
          course_grading_setup_edit_policy: "instructors_only",
          effective_grading_setup_edit_policy: "instructors_only",
          can_edit_grading_setup: true,
        }),
      );
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/" && method === "GET") {
      return Promise.resolve(
        jsonResponse(unpublishFailed ? (opts.refreshedPdf ?? pdf) : pdf),
      );
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/" && method === "PATCH") {
      if (opts.patchStatus && opts.patchStatus >= 400) {
        return Promise.resolve(
          jsonResponse(
            opts.patchBody ?? { code: "conflict", detail: "Stale revision.", request_id: "" },
            opts.patchStatus,
          ),
        );
      }
      return Promise.resolve(
        jsonResponse({ ...(pdf as object), ...(parsed as object), revision: 3 }),
      );
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/" && method === "DELETE") {
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    if (
      url === "/api/v1/courses/1/pdf-assignments/7/publish/" &&
      method === "POST"
    ) {
      return Promise.resolve(
        jsonResponse({ ...(pdf as object), state: "published", revision: 3 }),
      );
    }
    if (
      url === "/api/v1/courses/1/pdf-assignments/7/unpublish/" &&
      method === "POST"
    ) {
      if (opts.unpublishStatus && opts.unpublishStatus >= 400) {
        unpublishFailed = true;
        return Promise.resolve(
          jsonResponse(
            opts.unpublishBody ?? {
              code: "conflict",
              detail: "This assignment has learner submissions and can no longer be unpublished.",
              request_id: "",
            },
            opts.unpublishStatus,
          ),
        );
      }
      return Promise.resolve(
        jsonResponse({ ...(pdf as object), state: "draft", revision: 3 }),
      );
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/template/" && method === "GET") {
      if (opts.deferTemplate) {
        return new Promise<Response>(() => {});
      }
      return Promise.resolve(
        jsonResponse({
          id: 3,
          pdf_id: 7,
          assignment_id: 5,
          current_revision: {
            id: 30,
            revision: 2,
            page_count: 2,
            page_dimensions: [[612, 792], [612, 792]],
            regions: [],
            settings: {},
            processing_version: "test",
            created_at: "2026-01-01T00:00:00Z",
          },
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        }),
      );
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/groups/" && method === "GET") {
      return Promise.resolve(jsonResponse(groups));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/groups/" && method === "POST") {
      return Promise.resolve(
        jsonResponse({ id: 12, members: [{ enrollment_id: 23, name: "Pat Lee" }] }),
      );
    }
    if (
      url === "/api/v1/courses/1/pdf-assignments/7/groups/11/members/" &&
      method === "PUT"
    ) {
      return Promise.resolve(jsonResponse({ id: 11, members: [] }));
    }
    if (url === "/api/v1/courses/1/pdf-assignments/7/groups/11/" && method === "DELETE") {
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/courses/1/assignments/5"]}>
      <Routes>
        <Route
          path="/courses/:courseId/assignments/:assignmentId"
          element={<PdfAssignmentPage />}
        />
        <Route
          path="/courses/:courseId/assignments"
          element={<div>assignments list</div>}
        />
      </Routes>
    </MemoryRouter>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("PdfAssignmentPage", () => {
  it("shows assignment details and the groups panel", async () => {
    stubFetch();
    renderPage();
    expect(await screen.findByRole("heading", { name: "Settings", level: 1 })).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: creating and configuring assignments/ }),
    ).toHaveAttribute("href", "/help/pdf-assignments-staff#creating-and-configuring");
    expect(screen.getByText("25.00 pts")).toBeInTheDocument();
    const openInput = screen.getByLabelText(/Opens at/);
    const dueInput = screen.getByLabelText(/Due at/);
    const maxInput = screen.getByLabelText("LMS max points");
    expect(openInput.compareDocumentPosition(dueInput)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(dueInput.compareDocumentPosition(maxInput)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    const description = screen.getByRole("textbox", {
      name: "Description (Markdown, shown to students)",
    });
    expect(description).toHaveAttribute(
      "aria-describedby",
      "pdfs-description-markdown-hint",
    );
    expect(screen.getByRole("button", { name: "Bulleted list" })).toBeInTheDocument();
    // Groups panel loads the staff groups document.
    expect(await screen.findByText("Group #11")).toBeInTheDocument();
    expect(screen.getByText("Pat Lee")).toBeInTheDocument();
  });

  it("saves settings with the expected revision", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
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
    fireEvent.change(screen.getByLabelText(/Due at/), {
      target: { value: "2026-02-14T10:00" },
    });
    expect(screen.queryByText("Settings saved.")).not.toBeInTheDocument();
  });

  it("hides the groups panel when group submissions are off", async () => {
    stubFetch({ ...PDF, group_submissions: false }, { groups: [], students: [] });
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    expect(screen.queryByRole("heading", { name: "Groups" })).not.toBeInTheDocument();
  });

  it("publishes a draft assignment and unpublishes a published one", async () => {
    const requests = stubFetch({ ...PDF, state: "draft" });
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    expect(screen.getByText("Draft")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Publish assignment" }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm publish" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/pdf-assignments/7/publish/" &&
            r.method === "POST",
        ),
      ).toBe(true),
    );
    const publish = requests.find((r) => r.url.endsWith("/publish/"));
    expect(publish?.body).toEqual({ expected_revision: 2 });
    // The stubbed response flips state to published, so the button swaps.
    expect(
      await screen.findByRole("button", { name: "Unpublish" }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Unpublish" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm unpublish" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/pdf-assignments/7/unpublish/" &&
            r.method === "POST",
        ),
      ).toBe(true),
    );
    expect(
      await screen.findByRole("button", { name: "Publish assignment" }),
    ).toBeInTheDocument();
  });


  it("keeps the unpublish error visible when a concurrent submission hides the action", async () => {
    stubFetch(PDF, GROUPS_DOC, {
      unpublishStatus: 409,
      refreshedPdf: { ...PDF, can_unpublish: false, can_delete: false },
    });
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    fireEvent.click(screen.getByRole("button", { name: "Unpublish" }));
    fireEvent.click(await screen.findByRole("button", { name: "Confirm unpublish" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "learner submissions and can no longer be unpublished",
    );
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Unpublish" })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole("alert")).toHaveTextContent(
      "learner submissions and can no longer be unpublished",
    );
  });

  it("hides Unpublish once submission work exists", async () => {
    stubFetch({ ...PDF, can_unpublish: false, can_delete: false });
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    expect(screen.queryByRole("button", { name: "Unpublish" })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Publish assignment" }),
    ).not.toBeInTheDocument();
  });

  it("renders template-status loading as non-live standalone copy", async () => {
    stubFetch({ ...PDF, submission_format: "fixed" }, GROUPS_DOC, {
      deferTemplate: true,
    });
    renderPage();

    const loading = await screen.findByText("Loading template status…");
    expect(loading.tagName).toBe("P");
    expect(loading).not.toHaveAttribute("role");
  });

  it("shows the fixed-length template section only for fixed assignments", async () => {
    stubFetch({ ...PDF, submission_format: "fixed" });
    renderPage();
    expect(
      await screen.findByRole("heading", { name: "Fixed-length template" }),
    ).toBeInTheDocument();
    expect(await screen.findByText(/revision 2, 2 pages/i)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Edit template regions" }),
    ).toHaveAttribute("href", "/courses/1/assignments/5/template");
    expect(
      screen.getByRole("link", { name: "Download template PDF" }),
    ).toHaveAttribute(
      "href",
      "/api/v1/courses/1/pdf-assignments/7/template/file/",
    );
  });

  it("hides the template section for variable-length assignments", async () => {
    stubFetch({ ...PDF, submission_format: "variable" });
    renderPage();
    await screen.findByRole("heading", { name: "Settings" });
    expect(
      screen.queryByRole("heading", { name: "Fixed-length template" }),
    ).not.toBeInTheDocument();
  });

  it("deletes the assignment after confirmation", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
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
    const del = requests.find((r) => r.method === "DELETE");
    expect(del?.body).toEqual({ expected_revision: 2 });
    expect(await screen.findByText("assignments list")).toBeInTheDocument();
  });

  it("edits max points for an unlinked assignment", async () => {
    const requests = stubFetch({ ...(PDF as object), lms_linked: false });
    renderPage();

    const input = await screen.findByLabelText("Max points");
    expect(input).not.toHaveAttribute("readonly");
    fireEvent.change(input, { target: { value: "30.50" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

    await waitFor(() => {
      const patch = requests.find(
        (r) => r.url === "/api/v1/courses/1/pdf-assignments/7/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({ points_possible: "30.50" });
    });
  });

  it("keeps max points read-only for a linked assignment", async () => {
    const requests = stubFetch();
    renderPage();

    const input = await screen.findByLabelText("LMS max points");
    expect(input).toHaveAttribute("readonly");
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

    await waitFor(() => {
      const patch = requests.find(
        (r) => r.url === "/api/v1/courses/1/pdf-assignments/7/" && r.method === "PATCH",
      );
      expect(patch?.body as Record<string, unknown>).not.toHaveProperty("points_possible");
    });
  });

  it("keeps edited settings when the save conflicts", async () => {
    stubFetch(PDF, GROUPS_DOC, { patchStatus: 409 });
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    const dueInput = screen.getByLabelText(/Due at/);
    fireEvent.change(dueInput, { target: { value: "2026-02-13T10:00" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Stale revision.");
    expect(dueInput).toHaveValue("2026-02-13T10:00");
  });

  it("creates a group through the pdf-assignment endpoints", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByRole("heading", { name: "Settings", level: 1 });
    fireEvent.click(await screen.findByRole("button", { name: "New group" }));
    fireEvent.click(screen.getByLabelText("Pat Lee"));
    fireEvent.click(screen.getByRole("button", { name: "Save members" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/pdf-assignments/7/groups/" &&
            r.method === "POST",
        ),
      ).toBe(true),
    );
    const post = requests.find((r) => r.method === "POST");
    expect(post?.body).toEqual({ member_enrollment_ids: [23] });
  });

  it("adds an ungrouped student to a group and deletes a group", async () => {
    const requests = stubFetch();
    renderPage();
    await screen.findByText("Group #11");
    fireEvent.change(screen.getByLabelText("Add Pat Lee to a group"), {
      target: { value: "11" },
    });
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/pdf-assignments/7/groups/11/members/" &&
            r.method === "PUT",
        ),
      ).toBe(true),
    );
    const put = requests.find((r) => r.method === "PUT");
    expect(put?.body).toEqual({ member_enrollment_ids: [21, 22, 23] });

    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() =>
      expect(
        requests.some(
          (r) =>
            r.url === "/api/v1/courses/1/pdf-assignments/7/groups/11/" &&
            r.method === "DELETE",
        ),
      ).toBe(true),
    );
  });
});
