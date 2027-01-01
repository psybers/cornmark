import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  createMemoryRouter,
  createRoutesFromElements,
  RouterProvider,
} from "react-router";
import { describe, expect, it, vi } from "vitest";

import { appRoutes } from "../App";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const REVIEW = {
  assignment_id: 7,
  leaf_question_count: 2,
  counts: {
    eligible: 3,
    incomplete: 1,
    missing: 1,
    excluded: 1,
    import_failed: 0,
    pending_replacement: 0,
  },
  complete_count: 2,
  totals: {
    count: 2,
    mean: "13.00",
    median: "13.00",
    stddev: "1.00",
    min: "12.00",
    max: "14.00",
  },
  per_question: [
    {
      question_id: 11,
      title: "Part A",
      points: "10.00",
      graded: 2,
      applicable: 2,
      complete: true,
      count: 2,
      mean: "9.00",
      median: "9.00",
      stddev: "1.00",
      min: "8.00",
      max: "10.00",
    },
    {
      question_id: 12,
      title: "Part B",
      points: "10.00",
      graded: 2,
      applicable: 2,
      complete: true,
      count: 2,
      mean: "4.00",
      median: "4.00",
      stddev: "2.00",
      min: "2.00",
      max: "6.00",
    },
  ],
  histogram: [
    { lower: "12.00", upper: "12.20", count: 1 },
    { lower: "12.20", upper: "12.40", count: 0 },
    { lower: "13.80", upper: "14.00", count: 1 },
  ],
  students: [
    {
      submission_id: 5,
      student_name: "Amy First",
      student_name_is_person: true,
      state: "complete",
      scores: { "11": "8.00", "12": "6.00" },
      total: "14.00",
      version_id: 101,
      first_ungraded_question_id: null,
    },
    {
      submission_id: 6,
      student_name: "Bob Second",
      student_name_is_person: true,
      state: "complete",
      scores: { "11": "10.00", "12": "2.00" },
      total: "12.00",
      version_id: 102,
      first_ungraded_question_id: null,
    },
    {
      submission_id: 7,
      student_name: "Cid Third",
      student_name_is_person: true,
      state: "incomplete",
      scores: { "11": "9.00", "12": null },
      total: null,
      version_id: 103,
      first_ungraded_question_id: 12,
    },
  ],
};

const APPROVAL_STATE = {
  grading_revision: 3,
  approval: null,
  approval_current: false,
  blockers: [],
};

const PREVIEW = {
  assignment_id: 7,
  grading_revision: 3,
  destination: {
    provider: "fake",
    base_url: "fake://t",
    external_assignment_id: "ext-1",
    name: "Exam 1",
  },
  approval: null,
  approval_current: false,
  blockers: [],
  counts: REVIEW.counts,
  complete_count: 2,
  students: [
    { submission_id: 5, student_name: "Amy First", total: "14.00" },
    { submission_id: 6, student_name: "Bob Second", total: "12.00" },
  ],
  needs_reexport: 0,
};

const COURSE = {
  id: "c1",
  name: "Bio 101",
  role: "instructor",
  has_lms: true,
  can_release_grades: true,
  can_export_grades: true,
};

const RELEASE_STATE = {
  released: false,
  released_at: null,
  released_by_email: null,
};

const EXPORT_BATCH = {
  id: 3,
  assignment_id: 7,
  status: "succeeded",
  grading_revision: 3,
  reexport: false,
  destination: {
    provider: "fake",
    base_url: "fake://t",
    external_assignment_id: "ext-1",
    name: "Exam 1",
  },
  requested_by_email: "instructor@example.com",
  created_at: "2026-01-02T00:00:00Z",
  outcome_counts: { accepted: 2, failed: 0, uncertain: 0, not_sent: 0, pending: 0, sent: 0 },
};

const EXPORT_DETAIL = {
  ...EXPORT_BATCH,
  job_status: "succeeded",
  approval_id: 9,
  items: [
    {
      id: 31,
      submission_id: 5,
      student_name: "Amy Export",
      provider_user_id: "u-amy",
      intended_total: "14.00",
      status: "accepted",
      attempts: 1,
      error: null,
      needs_reexport: false,
      version_id: 101,
    },
    {
      id: 32,
      submission_id: 6,
      student_name: "Bob Export",
      provider_user_id: "u-bob",
      intended_total: "12.00",
      status: "failed",
      attempts: 1,
      error: "LMSProviderError: Canvas error 400",
      needs_reexport: false,
      version_id: 102,
    },
  ],
};

function stubApi(
  review: unknown = REVIEW,
  approval: unknown = APPROVAL_STATE,
  preview: unknown = PREVIEW,
  course: unknown = COURSE,
  exports: unknown[] = [],
  opts: {
    exportListFails?: boolean;
    exportDetailFails?: boolean;
    release?: unknown;
  } = {},
) {
  let approved = false;
  let released = false;
  let exportListCalls = 0;
  let exportDetailCalls = 0;
  const serverError = (detail: string) =>
    jsonResponse({ detail, code: "server_error", request_id: "t" }, 500);
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "t" }));
    }
    if (url.endsWith("/grading/review/approval/")) {
      const state = approval as Record<string, unknown>;
      return Promise.resolve(
        jsonResponse({
          ...state,
          approval_current: approved || state.approval_current,
          approval: approved
            ? {
                id: 9,
                approved_by_email: "instructor@example.com",
                grading_revision: state.grading_revision,
                created_at: "2026-01-01T00:00:00Z",
                snapshot: {},
              }
            : state.approval,
        }),
      );
    }
    if (url.endsWith("/grading/review/approve/")) {
      approved = true;
      return Promise.resolve(
        jsonResponse({
          id: 9,
          approved_by_email: "instructor@example.com",
          grading_revision: 3,
          created_at: "2026-01-01T00:00:00Z",
          snapshot: {},
        }),
      );
    }
    if (url.endsWith("/grading/review/export-preview/")) {
      return Promise.resolve(jsonResponse(preview));
    }
    if (/\/grading\/export\/\d+\/reconcile\/$/.test(url)) {
      return Promise.resolve(jsonResponse(EXPORT_DETAIL));
    }
    if (/\/grading\/export\/\d+\/retry\/$/.test(url)) {
      return Promise.resolve(jsonResponse(EXPORT_BATCH, 202));
    }
    if (/\/grading\/export\/\d+\/$/.test(url)) {
      exportDetailCalls += 1;
      if (opts.exportDetailFails && exportDetailCalls === 1) {
        return Promise.resolve(serverError("outcomes unavailable"));
      }
      return Promise.resolve(jsonResponse(EXPORT_DETAIL));
    }
    if (url.endsWith("/grading/release/")) {
      if (method === "POST") {
        released = true;
        return Promise.resolve(
          jsonResponse({
            released: true,
            released_at: "2026-01-03T00:00:00Z",
            released_by_email: "instructor@example.com",
          }),
        );
      }
      return Promise.resolve(
        jsonResponse(
          released
            ? {
                released: true,
                released_at: "2026-01-03T00:00:00Z",
                released_by_email: "instructor@example.com",
              }
            : (opts.release ?? RELEASE_STATE),
        ),
      );
    }
    if (url.endsWith("/grading/export/")) {
      if (method === "POST") {
        return Promise.resolve(jsonResponse(EXPORT_BATCH, 202));
      }
      exportListCalls += 1;
      if (opts.exportListFails && exportListCalls === 1) {
        return Promise.resolve(serverError("history unavailable"));
      }
      return Promise.resolve(jsonResponse(exports));
    }
    if (url.endsWith("/grading/export/reexport/")) {
      return Promise.resolve(
        jsonResponse({ ...EXPORT_BATCH, id: 4, reexport: true }, 202),
      );
    }
    if (url.endsWith("/grading/regrade-requests/")) {
      return Promise.resolve(jsonResponse([]));
    }
    if (url.endsWith("/pdf-assignments/8/regrade-requests/")) {
      return Promise.resolve(jsonResponse([]));
    }
    if (url.endsWith("/grading/review/")) {
      return Promise.resolve(jsonResponse(review));
    }
    if (url === "/api/v1/courses/c1/") {
      return Promise.resolve(jsonResponse(course));
    }
    if (url === "/api/v1/courses/c1/assignments/7/") {
      return Promise.resolve(
        jsonResponse({
          id: "7",
          has_pdf_assignment: false,
          has_quiz: false,
          has_code_project: false,
        }),
      );
    }
    return Promise.resolve(
      jsonResponse({ detail: "not found", code: "not_found", request_id: "t" }, 404),
    );
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

function renderApp() {
  const router = createMemoryRouter(createRoutesFromElements(appRoutes), {
    initialEntries: ["/courses/c1/exams/7/review"],
  });
  return render(<RouterProvider router={router} />);
}

describe("ReviewPage", () => {
  it("renders labeled counts, statistics, histogram, and student totals", async () => {
    stubApi();
    renderApp();

    expect(
      await screen.findByRole("heading", { name: "Review & export" }),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(document.title).toBe("CornMark — Exam review & export"),
    );

    // Evidence comes before consequential release/approval/export controls.
    const studentTotalsHeading = await screen.findByRole("heading", {
      name: "Student totals",
    });
    const releaseHeading = screen.getByRole("heading", {
      name: "Learner grade release",
    });
    expect(
      studentTotalsHeading.compareDocumentPosition(releaseHeading) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    // Readiness checklist summarizes the current action scope from existing payloads.
    const readiness = screen.getByRole("region", {
      name: "Release and export readiness",
    });
    expect(within(readiness).getByText("2 of 3 eligible submissions")).toBeInTheDocument();
    expect(within(readiness).getByText("1 active submission")).toBeInTheDocument();
    expect(within(readiness).getByText("1 missing · 1 excluded")).toBeInTheDocument();
    expect(within(readiness).getByText("0 import failed · 0 pending attempts")).toBeInTheDocument();
    expect(within(readiness).getByText("Not approved")).toBeInTheDocument();
    expect(
      within(readiness).getByText("Exam 1 (fake: ext-1)"),
    ).toBeInTheDocument();
    expect(
      within(readiness).getByText("Preview matches current review revision 3"),
    ).toBeInTheDocument();
    expect(within(readiness).getByText("2 approved learner grade totals")).toBeInTheDocument();

    // Eligibility denominator and distinct non-eligible counts.
    expect(await screen.findByText("Eligible:")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: review, release, and export/ }),
    ).toHaveAttribute("href", "/help/grading-review-export#review-learner-release-and-export");
    expect(screen.getByText("Fully graded:")).toBeInTheDocument();
    expect(screen.getByText("Incomplete:")).toBeInTheDocument();
    expect(screen.getByText("Missing:")).toBeInTheDocument();
    expect(screen.getByText("Excluded:")).toBeInTheDocument();
    expect(
      screen.getByText(/Total-score statistics cover only the 2 fully graded/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Per-question statistics appear once that question is graded/),
    ).toBeInTheDocument();

    // Distribution stats (Mean also heads the per-question table).
    expect(screen.getAllByText("Mean").length).toBeGreaterThan(0);
    expect(screen.getAllByText("13.00").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Std dev").length).toBeGreaterThan(0);
    expect(screen.getAllByText("1.00").length).toBeGreaterThan(0);

    // Histogram bucket labels and counts.
    expect(screen.getByText("12.00–12.20")).toBeInTheDocument();

    // Per-question breakdown rows expose the graded/applicable denominator.
    expect(screen.getByText("Part A")).toBeInTheDocument();
    expect(screen.getByText("Part B")).toBeInTheDocument();
    expect(screen.getAllByText("2 of 2")).toHaveLength(2);

    // Student totals: complete rows show totals, incomplete shows dash.
    // (Names also appear in the export-preview score snapshot.)
    expect(screen.getAllByText("Amy First").length).toBeGreaterThan(0);
    expect(screen.getAllByText("14.00").length).toBeGreaterThan(0);
    expect(screen.getByText("Cid Third")).toBeInTheDocument();

    // Student totals names link into the grading workspace — at the
    // first ungraded question when one exists, else the default view.
    const totals = screen.getByRole("region", { name: "Student totals" });
    const totalsTable = within(totals).getByRole("region", {
      name: "Student totals table",
    });
    expect(within(totalsTable).getByText("Incomplete")).toBeInTheDocument();
    expect(
      within(totals).getByRole("link", { name: "Amy First" }),
    ).toHaveAttribute(
      "href",
      "/courses/c1/exams/7/grading/101",
    );
    expect(
      within(totals).getByRole("link", { name: "Cid Third" }),
    ).toHaveAttribute(
      "href",
      "/courses/c1/exams/7/grading/103?question=12",
    );

    // CSV export link points at the authenticated endpoint.
    const csv = screen.getByRole("link", { name: "Download CSV" });
    expect(csv).toHaveAttribute(
      "href",
      "/api/v1/courses/c1/assignments/7/grading/review/export/",
    );

    // Canvas gradebook-import CSV link.
    const gradebookCsv = screen.getByRole("link", { name: "Download gradebook CSV" });
    expect(gradebookCsv).toHaveAttribute(
      "href",
      "/api/v1/courses/c1/assignments/7/grading/review/gradebook-export/",
    );
    expect(
      screen.getByText(
        "The gradebook CSV uses the Canvas import format and includes student names and IDs.",
      ),
    ).toBeInTheDocument();

    // Export preview shows destination, explicit scope, revision, and score snapshot.
    expect(screen.getByText("Export preview")).toBeInTheDocument();
    expect(screen.getAllByText(/fake: ext-1/).length).toBeGreaterThan(0);
    expect(
      screen.getByText(/Export scope now: approved-total count is 2 approved learner grade totals at revision 3/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Writes are limited to the approved fully graded rows shown in the score snapshot/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Counted omissions include 1 active incomplete submission, 1 missing submission, and 1 excluded submission; this is not an exhaustive omission breakdown/),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Score snapshot (2)", { selector: "summary" }),
    ).toBeInTheDocument();
  });

  it("searches, filters, and sorts student totals", async () => {
    stubApi();
    renderApp();
    const totals = await screen.findByRole("region", { name: "Student totals" });
    await within(totals).findByText("Amy First");

    fireEvent.change(screen.getByLabelText("Search student"), {
      target: { value: "cid" },
    });
    expect(within(totals).getByText("Cid Third")).toBeInTheDocument();
    expect(within(totals).queryByText("Amy First")).not.toBeInTheDocument();
    expect(screen.getByText("Showing 1 of 3 students.")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Search student"), {
      target: { value: "" },
    });
    fireEvent.change(screen.getByLabelText("Grading state"), {
      target: { value: "complete" },
    });
    expect(within(totals).getByText("Amy First")).toBeInTheDocument();
    expect(within(totals).queryByText("Cid Third")).not.toBeInTheDocument();

    expect(screen.queryByLabelText("Sort")).not.toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", {
        name: "Total, not sorted. Activate to sort high to low",
      }),
    );
    expect(screen.getByRole("columnheader", { name: /Total/ })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
    expect(screen.getByRole("columnheader", { name: /Student/ })).not.toHaveAttribute("aria-sort");
    let rows = within(totals).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Amy First");
    expect(rows[2]).toHaveTextContent("Bob Second");

    await userEvent.click(
      screen.getByRole("button", {
        name: "Total, sorted high to low. Activate to sort low to high",
      }),
    );
    expect(screen.getByRole("columnheader", { name: /Total/ })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
    rows = within(totals).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("Bob Second");
    expect(rows[2]).toHaveTextContent("Amy First");

    await userEvent.click(
      screen.getByRole("button", {
        name: "Student, not sorted. Activate to sort by first last, A–Z",
      }),
    );
    expect(screen.getByRole("columnheader", { name: /Student/ })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
    expect(screen.getByRole("columnheader", { name: /Total/ })).not.toHaveAttribute("aria-sort");
  });

  it("sorts student totals by first-last or last-first name order", async () => {
    const students = REVIEW.students.map((student, index) => ({
      ...student,
      student_name: index === 0 ? "Alex Zulu" : index === 1 ? "Zulu Alpha" : "Casey Middle",
    }));
    stubApi({ ...REVIEW, students });
    renderApp();
    const totals = await screen.findByRole("region", { name: "Student totals" });
    await within(totals).findByText("Alex Zulu");

    const rowOrder = () =>
      within(totals).getAllByRole("row").map((row) => row.textContent ?? "");
    const alexIndex = () => rowOrder().findIndex((text) => text.includes("Alex Zulu"));
    const zuluIndex = () => rowOrder().findIndex((text) => text.includes("Zulu Alpha"));
    expect(screen.queryByLabelText("Sort")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", {
        name: "Name format: first last. Activate to use last, first",
      }),
    ).toBeInTheDocument();
    expect(alexIndex()).toBeLessThan(zuluIndex());

    await userEvent.click(
      screen.getByRole("button", {
        name: "Name format: first last. Activate to use last, first",
      }),
    );
    const formattedAlexIndex = () =>
      rowOrder().findIndex((text) => text.includes("Zulu, Alex"));
    const formattedZuluIndex = () =>
      rowOrder().findIndex((text) => text.includes("Alpha, Zulu"));
    expect(formattedZuluIndex()).toBeLessThan(formattedAlexIndex());
    expect(within(totals).queryByText("Alex Zulu")).not.toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", {
        name: "Student, sorted by last, first, A–Z. Activate to sort Z–A",
      }),
    );
    expect(formattedAlexIndex()).toBeLessThan(formattedZuluIndex());
    expect(
      screen.getByRole("button", {
        name: "Total, not sorted. Activate to sort high to low",
      }),
    ).toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", {
        name: "Total, not sorted. Activate to sort high to low",
      }),
    );
    expect(within(totals).getByText("Zulu, Alex")).toBeInTheDocument();
    expect(within(totals).queryByText("Alex Zulu")).not.toBeInTheDocument();
    await userEvent.click(
      screen.getByRole("button", {
        name: "Student, not sorted. Activate to sort by last, first, Z–A",
      }),
    );
    expect(formattedAlexIndex()).toBeLessThan(formattedZuluIndex());
    expect(screen.getByRole("columnheader", { name: /Student/ })).toHaveAttribute(
      "aria-sort",
      "descending",
    );

    fireEvent.change(screen.getByLabelText("Search student"), {
      target: { value: "Zulu, Alex" },
    });
    expect(within(totals).getByText("Zulu, Alex")).toBeInTheDocument();
    expect(within(totals).queryByText("Alpha, Zulu")).not.toBeInTheDocument();
  });

  it("paginates student totals", async () => {
    const students = Array.from({ length: 51 }, (_, index) => ({
      submission_id: 100 + index,
      student_name: index === 50 ? "Zed Last" : `Student ${String(index + 1).padStart(2, "0")}`,
      student_name_is_person: true,
      state: "complete",
      scores: { "11": "8.00", "12": "6.00" },
      total: "14.00",
      version_id: 200 + index,
      first_ungraded_question_id: null,
    }));
    stubApi({ ...REVIEW, students });
    renderApp();
    const totals = await screen.findByRole("region", { name: "Student totals" });

    await within(totals).findByText("Student 01");
    expect(within(totals).queryByText("Zed Last")).not.toBeInTheDocument();
    expect(screen.getByText(/Page 1 of 2/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Next/ }));
    expect(await within(totals).findByText("Zed Last")).toBeInTheDocument();
    expect(screen.getByText(/Page 2 of 2/)).toBeInTheDocument();
  });

  it("lets an instructor approve the current review", async () => {
    stubApi();
    renderApp();

    const button = await screen.findByRole("button", {
      name: "Approve current review",
    });
    fireEvent.click(button);

    await waitFor(() =>
      expect(
        screen.getByText("Approved at revision 3"),
      ).toBeInTheDocument(),
    );
    expect(screen.queryByRole("button", { name: /Approve/ })).not.toBeInTheDocument();
  });

  it("shows match blockers and hides approval for TAs", async () => {
    stubApi(
      REVIEW,
      {
        grading_revision: 3,
        approval: null,
        approval_current: false,
        blockers: [
          {
            packet_id: null,
            batch_id: 9,
            packet_index: null,
            code: "batch_pending",
            match_status: "processing",
          },
          {
            packet_id: null,
            batch_id: 10,
            packet_index: null,
            code: "batch_failed",
            match_status: "failed",
          },
          {
            packet_id: 41,
            batch_id: 2,
            packet_index: 0,
            code: "unverified_packet",
            match_status: "ambiguous",
          },
        ],
      },
      {
        ...PREVIEW,
        blockers: [
          {
            packet_id: null,
            batch_id: 9,
            packet_index: null,
            code: "batch_pending",
            match_status: "processing",
          },
          {
            packet_id: null,
            batch_id: 10,
            packet_index: null,
            code: "batch_failed",
            match_status: "failed",
          },
          {
            packet_id: 41,
            batch_id: 2,
            packet_index: 0,
            code: "unverified_packet",
            match_status: "ambiguous",
          },
        ],
      },
      { ...COURSE, role: "ta", can_export_grades: false },
    );
    renderApp();

    expect(
      await screen.findByText(/3 unresolved exam match issues block approval/),
    ).toBeInTheDocument();
    const batchLink = screen.getByRole("link", { name: "Batch 9" });
    expect(batchLink).toHaveAttribute(
      "href",
      "/courses/c1/exams/7/scan-batches?batch=9",
    );
    expect(screen.getByText(/scan batch is processing/)).toBeInTheDocument();
    expect(
      screen.getByText(/Next step: Open the scan batch to monitor splitting/),
    ).toBeInTheDocument();

    const failedBatchLink = screen.getByRole("link", { name: "Batch 10" });
    expect(failedBatchLink).toHaveAttribute(
      "href",
      "/courses/c1/exams/7/scan-batches?batch=10",
    );
    expect(screen.getByText(/scan splitting failed/)).toBeInTheDocument();
    expect(
      screen.getByText(/Next step: Open the scan batch and read the splitting error/),
    ).toBeInTheDocument();
    expect(screen.getByText(/re-upload the identical PDF to retry splitting/)).toBeInTheDocument();
    expect(screen.getByText(/delete the failed batch after the replacement is in place/)).toBeInTheDocument();
    expect(screen.getByText(/original failed batch continues to block approval/)).toBeInTheDocument();

    const packetLink = screen.getByRole("link", { name: "Batch 2, packet 1" });
    expect(packetLink).toHaveAttribute(
      "href",
      "/courses/c1/exams/7/verify-matches?batch=2&packet_number=1",
    );
    expect(screen.getByText(/ambiguous match awaiting verification/)).toBeInTheDocument();
    expect(
      screen.getByText(/Next step: Open the filtered packet in Verify Matches/),
    ).toBeInTheDocument();
    expect(screen.queryByText(/2\/0/)).not.toBeInTheDocument();
    expect(
      screen.getByText(/Batch numbers are system record identifiers/),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Approve/ }),
    ).not.toBeInTheDocument();
  });

  it("shows fully graded question statistics when no submission total is complete", async () => {
    stubApi({
      ...REVIEW,
      counts: {
        eligible: 1,
        incomplete: 1,
        missing: 0,
        excluded: 0,
        import_failed: 0,
        pending_replacement: 0,
      },
      complete_count: 0,
      totals: {
        count: 0,
        mean: null,
        median: null,
        stddev: null,
        min: null,
        max: null,
      },
      per_question: [
        {
          question_id: 11,
          title: "Part A",
          points: "10.00",
          graded: 1,
          applicable: 1,
          complete: true,
          count: 1,
          mean: "7.50",
          median: "7.50",
          stddev: "0.00",
          min: "7.50",
          max: "7.50",
        },
        {
          question_id: 12,
          title: "Part B",
          points: "10.00",
          graded: 0,
          applicable: 1,
          complete: false,
          count: 0,
          mean: null,
          median: null,
          stddev: null,
          min: null,
          max: null,
        },
      ],
      histogram: [],
    });
    renderApp();
    expect(
      await screen.findByText("No fully graded submission totals yet"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Total-score statistics and the histogram appear once/),
    ).toBeInTheDocument();
    expect(screen.queryByText("Students")).not.toBeInTheDocument();

    const table = screen.getByRole("region", {
      name: "Per-question breakdown table",
    });
    const partARow = within(table).getByRole("row", { name: /Part A/ });
    expect(within(partARow).getByText("1 of 1")).toBeInTheDocument();
    expect(within(partARow).getAllByText("7.50")).toHaveLength(4);
    const partBRow = within(table).getByRole("row", { name: /Part B/ });
    expect(within(partBRow).getByText("0 of 1")).toBeInTheDocument();
    expect(within(partBRow).getAllByText("—")).toHaveLength(6);
  });

  it("shows an error state when the review fetch fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/v1/courses/c1/assignments/7/") {
          return Promise.resolve(
            jsonResponse({
              id: "7",
              has_pdf_assignment: false,
              has_quiz: false,
              has_code_project: false,
            }),
          );
        }
        return Promise.resolve(
          jsonResponse(
            { detail: "boom", code: "server_error", request_id: "t" },
            500,
          ),
        );
      }),
    );
    renderApp();
    expect(
      await screen.findByText("Could not load review totals"),
    ).toBeInTheDocument();
  });

  const CURRENT_APPROVAL = {
    grading_revision: 3,
    approval: {
      id: 9,
      approved_by_email: "instructor@example.com",
      grading_revision: 3,
      created_at: "2026-01-01T00:00:00Z",
      snapshot: {},
    },
    approval_current: true,
    blockers: [],
  };

  it("lets an instructor start an export against a current approval", async () => {
    const fetchMock = stubApi(
      REVIEW,
      CURRENT_APPROVAL,
      PREVIEW,
      COURSE,
      [EXPORT_BATCH],
    );
    renderApp();

    const button = await screen.findByRole("button", {
      name: "Export grades to LMS",
    });
    fireEvent.click(button);
    expect(
      screen.getByText(/Export 2 approved learner grade totals — the current approved-total count/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Writes are limited to those approved fully graded rows/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/other omissions can include learners without submissions, work without an active version, excused work, and otherwise ineligible work/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Yes, export grades" }));

    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([input, init]) =>
            String(input).endsWith("/grading/export/") &&
            (init as RequestInit | undefined)?.method === "POST",
        ),
      ).toBe(true),
    );
    // The persisted batch appears with its outcome summary.
    expect(await screen.findByText("Succeeded")).toBeInTheDocument();
    expect(screen.getByText(/2 accepted/)).toBeInTheDocument();
  });

  it("hides the export action from TAs but still shows outcomes", async () => {
    stubApi(
      REVIEW,
      CURRENT_APPROVAL,
      PREVIEW,
      { ...COURSE, role: "ta", can_export_grades: false },
      [EXPORT_BATCH],
    );
    renderApp();

    expect(await screen.findByText("Succeeded")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Export grades to LMS" }),
    ).not.toBeInTheDocument();
  });

  it("expands a batch to show per-student outcomes", async () => {
    stubApi(REVIEW, CURRENT_APPROVAL, PREVIEW, COURSE, [EXPORT_BATCH]);
    renderApp();

    const toggle = await screen.findByRole("button", {
      name: "Show outcomes",
    });
    fireEvent.click(toggle);

    // Per-student outcomes: accepted total, failed outcome + error.
    expect(
      await screen.findByText("LMSProviderError: Canvas error 400"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Hide outcomes" }),
    ).toBeInTheDocument();
    expect(
      screen.getAllByRole("link", { name: "Amy Export" }).some((link) =>
        link.getAttribute("href") ===
        "/courses/c1/exams/7/grading/101",
      ),
    ).toBe(true);

    fireEvent.click(
      screen.getByRole("checkbox", { name: "Show only items needing action" }),
    );
    await waitFor(() =>
      expect(screen.queryByRole("link", { name: "Amy Export" })).not.toBeInTheDocument(),
    );
    expect(
      screen.getAllByRole("link", { name: "Bob Export" }).some((link) =>
        link.getAttribute("href") ===
        "/courses/c1/exams/7/grading/102",
      ),
    ).toBe(true);
    expect(screen.getByText(/Showing 1 of 2 items; 1 need action/)).toBeInTheDocument();
  });

  it("surfaces export-history load failures and retries", async () => {
    stubApi(REVIEW, CURRENT_APPROVAL, PREVIEW, COURSE, [EXPORT_BATCH], {
      exportListFails: true,
    });
    renderApp();

    // A failed history fetch must not masquerade as an empty list.
    expect(await screen.findByText("history unavailable")).toBeInTheDocument();
    expect(screen.queryByText("Succeeded")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Succeeded")).toBeInTheDocument();
    expect(screen.queryByText("history unavailable")).not.toBeInTheDocument();
  });

  it("surfaces outcome-detail load failures and retries", async () => {
    stubApi(REVIEW, CURRENT_APPROVAL, PREVIEW, COURSE, [EXPORT_BATCH], {
      exportDetailFails: true,
    });
    renderApp();

    fireEvent.click(
      await screen.findByRole("button", { name: "Show outcomes" }),
    );

    // A failed detail fetch must not look like a stalled load.
    expect(await screen.findByText("outcomes unavailable")).toBeInTheDocument();
    expect(screen.queryByText("Loading outcomes…")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(
      await screen.findByText("LMSProviderError: Canvas error 400"),
    ).toBeInTheDocument();
    expect(screen.queryByText("outcomes unavailable")).not.toBeInTheDocument();
  });

  const RETRYABLE_BATCH = {
    ...EXPORT_BATCH,
    status: "partial",
    outcome_counts: {
      accepted: 1,
      failed: 1,
      uncertain: 1,
      not_sent: 0,
      pending: 0,
      sent: 0,
    },
  };

  it("lets an instructor reconcile uncertain and retry failed items", async () => {
    const fetchMock = stubApi(
      REVIEW,
      CURRENT_APPROVAL,
      PREVIEW,
      COURSE,
      [RETRYABLE_BATCH],
    );
    renderApp();

    const reconcile = await screen.findByRole("button", {
      name: "Reconcile uncertain",
    });
    const retry = screen.getByRole("button", { name: "Retry failed" });

    fireEvent.click(reconcile);
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([input, init]) =>
            /\/grading\/export\/\d+\/reconcile\/$/.test(String(input)) &&
            (init as RequestInit | undefined)?.method === "POST",
        ),
      ).toBe(true),
    );

    fireEvent.click(retry);
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([input, init]) =>
            /\/grading\/export\/\d+\/retry\/$/.test(String(input)) &&
            (init as RequestInit | undefined)?.method === "POST",
        ),
      ).toBe(true),
    );
  });

  it("lets an instructor release grades to learners", async () => {
    const fetchMock = stubApi();
    renderApp();

    const button = await screen.findByRole("button", {
      name: "Release grades to learners",
    });
    fireEvent.click(button);
    expect(
      screen.getByText(/permanent course-wide release state change/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/2 fully graded submissions in active eligible review rows/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/1 incomplete submission in active eligible review rows/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/1 missing submission and 1 excluded submission; this work is not made graded or zero-filled/),
    ).toBeInTheDocument();
    const confirmation = screen.getByRole("group", {
      name: "Release grades to learners confirmation",
    });
    expect(
      within(confirmation).getByText(/Only learners with active matched exam work can open the released exam view/),
    ).toBeInTheDocument();
    expect(
      within(confirmation).getByText(/replacement awaiting staff acknowledgement can leave the view ungraded/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Yes, release grades" }));

    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([input, init]) =>
            String(input).endsWith("/grading/release/") &&
            (init as RequestInit | undefined)?.method === "POST",
        ),
      ).toBe(true),
    );
    expect(await screen.findByText("Grades released to learners")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Release grades to learners" }),
    ).not.toBeInTheDocument();
  });

  it("lets a TA release grades to learners", async () => {
    const fetchMock = stubApi(REVIEW, APPROVAL_STATE, PREVIEW, {
      ...COURSE,
      role: "ta",
    });
    renderApp();

    const button = await screen.findByRole("button", {
      name: "Release grades to learners",
    });
    fireEvent.click(button);
    fireEvent.click(screen.getByRole("button", { name: "Yes, release grades" }));

    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([input, init]) =>
            String(input).endsWith("/grading/release/") &&
            (init as RequestInit | undefined)?.method === "POST",
        ),
      ).toBe(true),
    );
    expect(await screen.findByText("Grades released to learners")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Approve current review" }),
    ).not.toBeInTheDocument();
  });

  it("shows the released state without a button when already released", async () => {
    stubApi(REVIEW, APPROVAL_STATE, PREVIEW, COURSE, [], {
      release: {
        released: true,
        released_at: "2026-01-03T00:00:00Z",
        released_by_email: "instructor@example.com",
      },
    });
    renderApp();

    expect(await screen.findByText("Grades released to learners")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Release grades to learners" }),
    ).not.toBeInTheDocument();
  });

  it("hides reconcile/retry controls from TAs", async () => {
    stubApi(REVIEW, CURRENT_APPROVAL, PREVIEW, { ...COURSE, role: "ta", can_export_grades: false }, [
      RETRYABLE_BATCH,
    ]);
    renderApp();

    expect(await screen.findByText("Partially exported")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Reconcile uncertain" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Retry failed" }),
    ).not.toBeInTheDocument();
    // TAs may download either CSV; LMS export mutations stay instructor-only.
    expect(
      screen.getByRole("link", { name: "Download gradebook CSV" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Download CSV" }),
    ).toBeInTheDocument();
  });

  it("offers a targeted re-export when approved scores changed", async () => {
    const fetchMock = stubApi(
      REVIEW,
      CURRENT_APPROVAL,
      { ...PREVIEW, needs_reexport: 2 },
      COURSE,
      [EXPORT_BATCH],
    );
    renderApp();

    const button = await screen.findByRole("button", {
      name: "Re-export 2 changed grades",
    });
    fireEvent.click(button);
    fireEvent.click(screen.getByRole("button", { name: "Yes, re-export grades" }));

    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          ([input, init]) =>
            String(input).endsWith("/grading/export/reexport/") &&
            (init as RequestInit | undefined)?.method === "POST",
        ),
      ).toBe(true),
    );
  });

  it("hides the re-export action without changed scores or from TAs", async () => {
    stubApi(REVIEW, CURRENT_APPROVAL, PREVIEW, { ...COURSE, role: "ta", can_export_grades: false }, [
      EXPORT_BATCH,
    ]);
    renderApp();
    expect(await screen.findByText("Succeeded")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Re-export .*changed grades/ }),
    ).not.toBeInTheDocument();
  });

  it("renders the regrade-request queue section", async () => {
    stubApi(REVIEW, CURRENT_APPROVAL, PREVIEW, COURSE, []);
    renderApp();
    expect(
      await screen.findByRole("heading", { name: "Regrade requests" }),
    ).toBeInTheDocument();
  });

  it("uses the PDF regrade queue for a PDF-backed assignment", async () => {
    stubApi(REVIEW, CURRENT_APPROVAL, PREVIEW, COURSE, [], {
      release: { ...RELEASE_STATE, pdf_id: 8 },
    });
    renderApp();
    expect(
      await screen.findByText(
        "Learner disputes on released PDF-assignment items appear here.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Help: review, release, and export/ }),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(document.title).toBe("CornMark — Assignment review & export"),
    );
  });

  it("uses PDF-specific release visibility copy in the confirmation", async () => {
    stubApi(REVIEW, CURRENT_APPROVAL, PREVIEW, COURSE, [], {
      release: { ...RELEASE_STATE, pdf_id: 8 },
    });
    renderApp();

    await screen.findByRole("button", { name: "Release grades to learners" });
    expect(screen.getByText("Approved-total count")).toBeInTheDocument();
    expect(
      screen.getByText(/Export scope now: approved-total count is 2 approved learner\/group grade totals/),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Release grades to learners" }));
    const confirmation = screen.getByRole("group", {
      name: "Release grades to learners confirmation",
    });
    expect(
      within(confirmation).getByText(/Approved learners can open the published assignment's released grade page even without eligible submitted work/),
    ).toBeInTheDocument();
    expect(
      within(confirmation).getByText(/active individual or group attempt/),
    ).toBeInTheDocument();
    expect(
      within(confirmation).getByText(/Learners whose work is missing or excluded, and learners with no active submitted work/),
    ).toBeInTheDocument();
    expect(
      within(confirmation).queryByText(/staff acknowledgement|replacement/),
    ).not.toBeInTheDocument();
  });


  it("hides LMS export affordances in a disconnected course while keeping release and CSV downloads", async () => {
    stubApi(REVIEW, APPROVAL_STATE, PREVIEW, { ...COURSE, has_lms: false }, [EXPORT_BATCH]);
    renderApp();

    expect(
      await screen.findByRole("heading", { name: "Review & export" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Download CSV" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Download gradebook CSV" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Release grades to learners" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Review approval" }),
    ).toBeInTheDocument();

    expect(screen.queryByText("Export preview")).not.toBeInTheDocument();
    expect(screen.queryByText("Export destination")).not.toBeInTheDocument();
    expect(screen.queryByText("Approved-total count")).not.toBeInTheDocument();
    expect(screen.queryByText("LMS export")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Export grades to LMS" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Re-export .*changed grades/ }),
    ).not.toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(/LMS/);

    fireEvent.click(screen.getByRole("button", { name: "Release grades to learners" }));
    const confirmation = screen.getByRole("group", {
      name: "Release grades to learners confirmation",
    });
    expect(within(confirmation).queryByText(/LMS/)).not.toBeInTheDocument();
  });
});
