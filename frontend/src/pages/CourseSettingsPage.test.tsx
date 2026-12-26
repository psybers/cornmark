import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import App from "../App";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const COURSE = {
  id: "c1",
  name: "Bio 101",
  description: "Cells and genetics (from Canvas).",
  term: "fall",
  year: 2025,
  role: "instructor",
  has_lms: true,
  last_sync_at: null,
  last_sync_error: "",
  last_roster_sync_at: "2026-01-01T00:00:00Z",
  sync_stale: false,
};

const SETTINGS = {
  name: "Bio 101",
  description: "Cells and genetics (from Canvas).",
  term: "fall",
  year: 2025,
  lms_name: "Bio 101",
  lms_description: "Cells and genetics (from Canvas).",
  lms_term: "fall",
  lms_year: 2025,
  anonymous_grading: false,
  regrade_request_window_days: 14,
  regrade_request_window_unlimited: false,
  rubric_default_scoring_mode: "deductive",
  rubric_default_allow_negative: true,
  rubric_default_allow_over_max: false,
  grading_setup_edit_policy: "instructors_only",
  grade_release_policy: "all_staff",
  grade_export_policy: "all_staff",
  extension_management_policy: "instructors_only",
  roster_update_policy: "all_staff",
};

function stubApi(overrides: Record<string, unknown> = {}) {
  const routes: Record<string, unknown> = {
    "/api/v1/auth/me/": { detail: "unauthenticated", code: "unauthenticated", request_id: "t" },
    "/api/v1/auth/csrf/": { csrf_token: "test-token" },
    "/api/v1/courses/c1/": { ...COURSE },
    "/api/v1/courses/c1/settings/": { ...SETTINGS },
    ...overrides,
  };
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    // Longest-prefix match so /settings/ isn't swallowed by /courses/c1/.
    const key = Object.keys(routes)
      .sort((a, b) => b.length - a.length)
      .find((k) => url === k || url.startsWith(`${k}?`) || url.startsWith(`${k}/`));
    const body = key
      ? routes[key]
      : { detail: "not found", code: "not_found", request_id: "t" };
    const method = init?.method ?? "GET";
    if (method !== "GET" && key === "/api/v1/courses/c1/settings/") {
      const payload = JSON.parse(String(init?.body ?? "{}")) as Record<
        string,
        unknown
      >;
      const merged: Record<string, unknown> = { ...SETTINGS, ...payload };
      // Mirror backend semantics: null clears the override back to lms_*.
      for (const field of ["name", "description", "term", "year"] as const) {
        if (payload[field] === null) {
          merged[field] = SETTINGS[`lms_${field}`];
        }
      }
      return Promise.resolve(jsonResponse(merged));
    }
    const isError =
      typeof body === "object" &&
      body !== null &&
      "code" in body &&
      (body.code === "unauthenticated" || body.code === "not_found");
    const status =
      typeof body === "object" &&
      body !== null &&
      "code" in body &&
      body.code === "unauthenticated"
        ? 401
        : isError
          ? 404
          : 200;
    return Promise.resolve(jsonResponse(body, status));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderApp(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
    </MemoryRouter>,
  );
}

function selectSettingsSection(name: string) {
  fireEvent.click(screen.getByRole("tab", { name }));
}

beforeEach(() => {
  stubApi();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("CourseSettingsPage", () => {
  it("shows effective values with LMS defaults and a Settings tab", async () => {
    renderApp("/courses/c1/settings");
    expect(await screen.findByLabelText("Course name")).toHaveValue("Bio 101");
    const courseHeading = screen.getByRole("heading", { name: "Course settings", level: 1 });
    expect(courseHeading).toBeInTheDocument();
    expect(courseHeading).toHaveClass("text-2xl", "font-semibold", "text-slate-900");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    const settingsTabs = screen.getByRole("tablist", {
      name: "Course settings sections",
    });
    expect(
      within(settingsTabs).getAllByRole("tab").map((tab) => tab.textContent),
    ).toEqual(["Course", "Permissions", "Grading", "Rubric defaults"]);
    const courseTab = within(settingsTabs).getByRole("tab", { name: "Course" });
    expect(courseTab).toHaveAttribute("aria-selected", "true");
    expect(courseTab).toHaveAttribute("tabindex", "0");
    expect(courseTab).toHaveClass("rounded", "bg-sky-50", "font-medium", "text-sky-700");
    const permissionsTab = within(settingsTabs).getByRole("tab", { name: "Permissions" });
    expect(permissionsTab).toHaveAttribute("tabindex", "-1");
    expect(permissionsTab).toHaveClass("rounded", "text-slate-600");
    const coursePanel = screen.getByRole("tabpanel", { name: "Course" });
    expect(coursePanel).toHaveAttribute("id", courseTab.getAttribute("aria-controls"));
    expect(coursePanel).toHaveAttribute("tabindex", "0");
    expect(
      screen.queryByRole("button", { name: "Save course permissions" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Save grading settings" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Save rubric defaults" }),
    ).not.toBeInTheDocument();
    expect(screen.getByLabelText("Description")).toHaveValue(
      "Cells and genetics (from Canvas).",
    );
    expect(screen.getByLabelText("Term")).toHaveValue("fall");
    expect(screen.getByLabelText("Year")).toHaveValue(2025);
    expect(screen.getAllByText(/LMS default:/).length).toBe(4);
    expect(screen.getByRole("link", { name: "Settings" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Roster" })).toHaveAttribute(
      "href",
      "/courses/c1/roster",
    );
  });

  it("shows contextual help links for each settings section", async () => {
    renderApp("/courses/c1/settings");

    expect(
      await screen.findByRole("link", {
        name: "Help: course details in Course settings",
      }),
    ).toHaveAttribute("href", "/help/course-settings#course-details");

    const cases = [
      [
        "Permissions",
        "Help: course permission policies in Course settings",
        "/help/course-settings#permissions",
      ],
      [
        "Grading",
        "Help: grading settings in Course settings",
        "/help/course-settings#grading-settings",
      ],
      [
        "Rubric defaults",
        "Help: rubric defaults in Course settings",
        "/help/course-settings#rubric-defaults",
      ],
    ] as const;
    for (const [tab, name, href] of cases) {
      selectSettingsSection(tab);
      expect(screen.getByRole("link", { name })).toHaveAttribute("href", href);
    }
  });

  it("hides LMS-specific settings and omits export policy writes for an unlinked course", async () => {
    const fetchMock = stubApi({
      "/api/v1/courses/c1/": { ...COURSE, has_lms: false },
      "/api/v1/courses/c1/settings/": {
        ...SETTINGS,
        lms_name: "",
        lms_description: "",
        lms_term: null,
        lms_year: null,
      },
    });
    renderApp("/courses/c1/settings");

    expect(await screen.findByLabelText("Course name")).toHaveValue("Bio 101");
    expect(document.body.textContent).not.toMatch(/LMS/i);
    expect(screen.getByRole("option", { name: "Not set" })).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Reset to LMS defaults" }),
    ).not.toBeInTheDocument();
    selectSettingsSection("Permissions");
    expect(
      screen.queryByLabelText(/who can export grades/i),
    ).not.toBeInTheDocument();

    fireEvent.change(
      screen.getByLabelText(/who can create and edit outlines and rubrics/i),
      { target: { value: "all_staff" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Save course permissions" }));

    expect(await screen.findByText("Course permissions saved.")).toBeInTheDocument();
    const patch = (fetchMock.mock.calls as unknown as [string, RequestInit][]).find(
      ([, init]) => init?.method === "PATCH",
    );
    expect(JSON.parse(String(patch?.[1].body))).toEqual({
      grading_setup_edit_policy: "all_staff",
      grade_release_policy: "all_staff",
      extension_management_policy: "instructors_only",
      roster_update_policy: "all_staff",
    });
  });

  it("hides LMS-specific read-only settings for an unlinked course", async () => {
    stubApi({
      "/api/v1/courses/c1/": { ...COURSE, has_lms: false, role: "ta" },
    });
    renderApp("/courses/c1/settings");

    await screen.findByRole("tab", { name: "Permissions" });
    selectSettingsSection("Permissions");
    expect(screen.getByText("Outline and rubric editing")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/LMS/i);
  });

  it("lets an instructor save overrides", async () => {
    const fetchMock = stubApi();
    renderApp("/courses/c1/settings");
    const nameInput = await screen.findByLabelText("Course name");
    fireEvent.change(nameInput, { target: { value: "Bio 101 (renamed)" } });
    fireEvent.change(screen.getByLabelText("Term"), { target: { value: "spring" } });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByText("Settings saved.")).toBeInTheDocument();
    const patch = (fetchMock.mock.calls as unknown as [string, RequestInit][]).find(
      ([, init]) => init?.method === "PATCH",
    );
    expect(patch).toBeDefined();
    expect(JSON.parse(String(patch?.[1].body))).toMatchObject({
      name: "Bio 101 (renamed)",
      term: "spring",
      year: 2025,
    });
    // The form keeps the new display name after saving; editing any field
    // clears stale success feedback without bespoke per-field wiring.
    expect(screen.getByLabelText("Course name")).toHaveValue("Bio 101 (renamed)");
    fireEvent.change(screen.getByLabelText("Year"), { target: { value: "2026" } });
    expect(screen.queryByText("Settings saved.")).not.toBeInTheDocument();
  });

  it("lets an instructor toggle anonymous grading", async () => {
    const fetchMock = stubApi();
    renderApp("/courses/c1/settings");
    await screen.findByRole("tab", { name: "Grading" });
    selectSettingsSection("Grading");
    const checkbox = await screen.findByRole("checkbox", {
      name: /anonymous grading/i,
    });
    expect(checkbox).not.toBeChecked();
    fireEvent.click(checkbox);
    fireEvent.click(
      screen.getByRole("button", { name: "Save grading settings" }),
    );

    expect(await screen.findByText("Grading settings saved.")).toBeInTheDocument();
    const patch = (fetchMock.mock.calls as unknown as [string, RequestInit][]).find(
      ([, init]) => init?.method === "PATCH",
    );
    expect(JSON.parse(String(patch?.[1].body))).toEqual({
      anonymous_grading: true,
      regrade_request_window_days: 14,
      regrade_request_window_unlimited: false,
    });
    fireEvent.click(checkbox);
    expect(screen.queryByText("Grading settings saved.")).not.toBeInTheDocument();
  });

  it("lets an instructor change the outline/rubric editing policy", async () => {
    const fetchMock = stubApi();
    renderApp("/courses/c1/settings");
    await screen.findByRole("tab", { name: "Permissions" });
    selectSettingsSection("Permissions");
    expect(
      screen.getByRole("heading", { name: "Course permissions", level: 1 }),
    ).toBeInTheDocument();
    const select = await screen.findByLabelText(
      /who can create and edit outlines and rubrics/i,
    );
    expect(select).toHaveValue("instructors_only");
    fireEvent.change(select, { target: { value: "all_staff" } });
    fireEvent.click(
      screen.getByRole("button", { name: "Save course permissions" }),
    );

    expect(await screen.findByText("Course permissions saved.")).toBeInTheDocument();
    const patch = (fetchMock.mock.calls as unknown as [string, RequestInit][]).find(
      ([, init]) => init?.method === "PATCH",
    );
    expect(JSON.parse(String(patch?.[1].body))).toEqual({
      grading_setup_edit_policy: "all_staff",
      grade_release_policy: "all_staff",
      grade_export_policy: "all_staff",
      extension_management_policy: "instructors_only",
      roster_update_policy: "all_staff",
    });
  });

  it("lets an instructor change staff-action policies", async () => {
    const fetchMock = stubApi();
    renderApp("/courses/c1/settings");
    await screen.findByRole("tab", { name: "Permissions" });
    selectSettingsSection("Permissions");

    fireEvent.change(await screen.findByLabelText(/who can release grades to learners/i), {
      target: { value: "instructors_only" },
    });
    fireEvent.change(screen.getByLabelText(/who can export grades to the lms/i), {
      target: { value: "instructors_only" },
    });
    fireEvent.change(screen.getByLabelText(/who can manage student extensions/i), {
      target: { value: "all_staff" },
    });
    fireEvent.change(screen.getByLabelText(/who can update the learner roster/i), {
      target: { value: "instructors_only" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save course permissions" }));

    expect(await screen.findByText("Course permissions saved.")).toBeInTheDocument();
    const patch = (fetchMock.mock.calls as unknown as [string, RequestInit][]).find(
      ([, init]) => init?.method === "PATCH",
    );
    expect(JSON.parse(String(patch?.[1].body))).toEqual({
      grading_setup_edit_policy: "instructors_only",
      grade_release_policy: "instructors_only",
      grade_export_policy: "instructors_only",
      extension_management_policy: "all_staff",
      roster_update_policy: "instructors_only",
    });
  });

  it("keeps unsaved grading edits when course details are saved", async () => {
    renderApp("/courses/c1/settings");
    await screen.findByRole("tab", { name: "Grading" });
    selectSettingsSection("Grading");
    fireEvent.click(
      screen.getByRole("checkbox", { name: /anonymous grading/i }),
    );
    selectSettingsSection("Course");
    fireEvent.change(await screen.findByLabelText("Course name"), {
      target: { value: "Bio 101 (renamed)" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save settings" }));

    expect(await screen.findByText("Settings saved.")).toBeInTheDocument();
    selectSettingsSection("Grading");
    expect(
      screen.getByRole("checkbox", { name: /anonymous grading/i }),
    ).toBeChecked();
    expect(screen.queryByText("Grading settings saved.")).not.toBeInTheDocument();
  });

  it("keeps unsaved grading edits when course permissions are saved", async () => {
    renderApp("/courses/c1/settings");
    await screen.findByRole("tab", { name: "Grading" });
    selectSettingsSection("Grading");
    fireEvent.click(
      screen.getByRole("checkbox", { name: /anonymous grading/i }),
    );
    selectSettingsSection("Permissions");
    fireEvent.change(
      screen.getByLabelText(/who can create and edit outlines and rubrics/i),
      { target: { value: "all_staff" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Save course permissions" }));

    expect(await screen.findByText("Course permissions saved.")).toBeInTheDocument();
    selectSettingsSection("Grading");
    expect(
      screen.getByRole("checkbox", { name: /anonymous grading/i }),
    ).toBeChecked();
    expect(screen.queryByText("Grading settings saved.")).not.toBeInTheDocument();
  });

  it("lets an instructor save rubric defaults", async () => {
    const fetchMock = stubApi();
    renderApp("/courses/c1/settings");
    await screen.findByRole("tab", { name: "Rubric defaults" });
    selectSettingsSection("Rubric defaults");
    const select = await screen.findByLabelText("Scoring method");
    expect(select).toHaveValue("deductive");
    fireEvent.change(select, { target: { value: "manual" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /allow negative/i }));
    fireEvent.click(screen.getByRole("checkbox", { name: /allow over max/i }));
    fireEvent.click(screen.getByRole("button", { name: "Save rubric defaults" }));

    expect(await screen.findByText("Rubric defaults saved.")).toBeInTheDocument();
    const patch = (fetchMock.mock.calls as unknown as [string, RequestInit][]).find(
      ([, init]) => init?.method === "PATCH",
    );
    expect(JSON.parse(String(patch?.[1].body))).toEqual({
      rubric_default_scoring_mode: "manual",
      rubric_default_allow_negative: false,
      rubric_default_allow_over_max: true,
    });
    fireEvent.change(select, { target: { value: "additive" } });
    expect(screen.queryByText("Rubric defaults saved.")).not.toBeInTheDocument();
  });

  it("requires confirmation before resetting to LMS defaults", async () => {
    const fetchMock = stubApi({
      "/api/v1/courses/c1/settings/": {
        ...SETTINGS,
        name: "Custom Name",
        term: "winter",
        year: 2030,
      },
    });
    renderApp("/courses/c1/settings");
    await screen.findByLabelText("Course name");
    fireEvent.click(screen.getByRole("button", { name: "Reset to LMS defaults" }));

    // No request is sent until the instructor confirms.
    expect(
      (fetchMock.mock.calls as unknown as [string, RequestInit][]).filter(
        ([, init]) => init?.method === "PATCH",
      ),
    ).toHaveLength(0);

    fireEvent.click(screen.getByRole("button", { name: "Keep" }));
    expect(screen.getByLabelText("Course name")).toHaveValue("Custom Name");
    expect(screen.getByRole("button", { name: "Reset to LMS defaults" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Reset to LMS defaults" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));

    await waitFor(() => {
      expect(screen.getByLabelText("Course name")).toHaveValue("Bio 101");
    });
    const patch = (fetchMock.mock.calls as unknown as [string, RequestInit][]).find(
      ([, init]) => init?.method === "PATCH",
    );
    expect(JSON.parse(String(patch?.[1].body))).toEqual({
      name: null,
      description: null,
      term: null,
      year: null,
    });
  });

  it("shows read-only values to TAs", async () => {
    stubApi({ "/api/v1/courses/c1/": { ...COURSE, role: "ta" } });
    renderApp("/courses/c1/settings");
    expect(await screen.findByText("Cells and genetics (from Canvas).")).toBeInTheDocument();
    expect(screen.queryByLabelText("Course name")).not.toBeInTheDocument();

    selectSettingsSection("Rubric defaults");
    const rubricPanel = screen.getByRole("tabpanel", { name: "Rubric defaults" });
    expect(within(rubricPanel).getByText("Deductive")).toBeInTheDocument();
    expect(within(rubricPanel).queryByLabelText("Scoring method")).not.toBeInTheDocument();

    // TAs can see the editing policy but not change it.
    selectSettingsSection("Permissions");
    const permissionsPanel = screen.getByRole("tabpanel", { name: "Permissions" });
    expect(
      within(permissionsPanel).getByText("Outline and rubric editing"),
    ).toBeInTheDocument();
    expect(within(permissionsPanel).getAllByText("Instructors only").length).toBeGreaterThan(0);
    expect(
      within(permissionsPanel).queryByLabelText(/who can create and edit outlines and rubrics/i),
    ).not.toBeInTheDocument();
    expect(
      within(permissionsPanel).getAllByText("Only course instructors can change these settings."),
    ).toHaveLength(1);
  });

  it("shows one section at a time and supports tab keyboard navigation", async () => {
    renderApp("/courses/c1/settings");
    const courseTab = await screen.findByRole("tab", { name: "Course" });
    expect(courseTab).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("button", { name: "Save settings" })).toBeInTheDocument();

    selectSettingsSection("Grading");
    const gradingTab = screen.getByRole("tab", { name: "Grading" });
    expect(gradingTab).toHaveAttribute("aria-selected", "true");
    expect(
      screen.getByRole("heading", { name: "Grading settings", level: 1 }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Save grading settings" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Save settings" }),
    ).not.toBeInTheDocument();

    gradingTab.focus();
    fireEvent.keyDown(gradingTab, { key: "ArrowRight" });
    const rubricTab = screen.getByRole("tab", { name: "Rubric defaults" });
    expect(rubricTab).toHaveAttribute("aria-selected", "true");
    expect(rubricTab).toHaveFocus();
    expect(
      screen.getByRole("button", { name: "Save rubric defaults" }),
    ).toBeInTheDocument();

    fireEvent.keyDown(rubricTab, { key: "ArrowRight" });
    expect(courseTab).toHaveAttribute("aria-selected", "true");
    expect(courseTab).toHaveFocus();

    fireEvent.keyDown(courseTab, { key: "End" });
    expect(rubricTab).toHaveAttribute("aria-selected", "true");
    expect(rubricTab).toHaveFocus();

    fireEvent.keyDown(rubricTab, { key: "Home" });
    expect(courseTab).toHaveAttribute("aria-selected", "true");
    expect(courseTab).toHaveFocus();
  });

  it("shows an error state when settings cannot load", async () => {
    stubApi({
      "/api/v1/courses/c1/settings/": {
        detail: "nope",
        code: "not_found",
        request_id: "t",
      },
    });
    renderApp("/courses/c1/settings");
    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Course settings", level: 1 })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });
});
