import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ProjectExportBatchList } from "./ProjectExportBatchList";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const BATCH = {
  id: 4,
  project_id: 2,
  status: "succeeded",
  results_revision: 3,
  version: 1,
  reexport: false,
  destination: { name: "Project" },
  requested_by_email: "instructor@example.com",
  created_at: "2026-01-02T00:00:00Z",
  outcome_counts: { accepted: 2, failed: 1 },
};

const ITEM = {
  id: 1,
  attempt_id: 7,
  enrollment_id: 4,
  student_name: "Learner One",
  provider_user_id: "s1",
  intended_total: "10.00",
  status: "accepted",
  attempts: 1,
  error: null,
  needs_reexport: false,
};

function stubFetch(detail: unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) => {
      if (url === "/api/v1/auth/csrf/") return Promise.resolve(jsonResponse({ csrf_token: "t" }));
      if (url === "/api/v1/courses/1/code-projects/2/exports/4/") {
        return Promise.resolve(jsonResponse(detail));
      }
      return Promise.resolve(jsonResponse({ detail: "not found" }, 404));
    }),
  );
}

afterEach(() => vi.unstubAllGlobals());

describe("ProjectExportBatchList", () => {
  it("links outcome rows to the selected project submission", async () => {
    stubFetch({ ...BATCH, job_status: "succeeded", approval_id: 2, items: [ITEM] });
    render(
      <MemoryRouter>
        <ProjectExportBatchList courseId="1" projectId={2} batches={[BATCH]} canExport onChanged={() => undefined} />
      </MemoryRouter>,
    );
    await userEvent.click(await screen.findByText(/Batch #4/));
    expect(await screen.findByRole("link", { name: "Learner One" })).toHaveAttribute(
      "href",
      "/courses/1/code-projects/2/submissions/7",
    );
  });

  it("filters outcomes to failed, uncertain, or changed items", async () => {
    const detail = {
      ...BATCH,
      job_status: "succeeded",
      approval_id: 2,
      items: [
        ITEM,
        { ...ITEM, id: 2, attempt_id: 8, student_name: "Learner Two", status: "uncertain" },
        { ...ITEM, id: 3, attempt_id: 9, student_name: "Learner Three", needs_reexport: true },
      ],
    };
    stubFetch(detail);
    render(
      <MemoryRouter>
        <ProjectExportBatchList courseId="1" projectId={2} batches={[BATCH]} canExport onChanged={() => undefined} />
      </MemoryRouter>,
    );
    await userEvent.click(await screen.findByText(/Batch #4/));
    expect(await screen.findByText("Learner One")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("checkbox", { name: "Show only items needing action" }));
    expect(screen.queryByText("Learner One")).not.toBeInTheDocument();
    expect(screen.getByText("Learner Two")).toBeInTheDocument();
    expect(screen.getByText("Learner Three")).toBeInTheDocument();
    expect(screen.getByText(/Showing 2 of 3 items; 2 need action/)).toBeInTheDocument();
  });
});
