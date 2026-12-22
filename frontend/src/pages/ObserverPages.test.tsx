import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useEffect } from "react";
import { MemoryRouter, Route, Routes, useParams } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { listLearnerExams } from "../api/client";
import {
  ObserverCourseList,
  ObserverCoursePickerPage,
  ObserverStudentLayout,
} from "./ObserverPages";
import { clearActiveObservation } from "../lib/observer";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const COURSES = [
  {
    id: "1",
    name: "Biology 101",
    targets: [
      { enrollment_id: 51, student_name: "Alex Doe" },
      { enrollment_id: 52, student_name: "Blake Doe" },
    ],
  },
];

function stubFetch(courses = COURSES) {
  const requests: { url: string; method: string }[] = [];
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    requests.push({ url, method: init?.method ?? "GET" });
    if (url === "/api/v1/observer/courses/") return Promise.resolve(jsonResponse(courses));
    if (url.startsWith("/api/v1/learner/courses/1/exams/")) {
      return Promise.resolve(jsonResponse([]));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

afterEach(() => {
  clearActiveObservation();
  vi.unstubAllGlobals();
});

describe("Observer course and student selection", () => {
  it("links a single available student directly to the student view", async () => {
    stubFetch([
      { id: "1", name: "Biology 101", targets: [{ enrollment_id: 51, student_name: "Alex Doe" }] },
    ]);
    render(
      <MemoryRouter>
        <ObserverCourseList />
      </MemoryRouter>,
    );
    const link = await screen.findByRole("link", { name: "Open student view" });
    expect(link).toHaveAttribute("href", "/observer/courses/1/students/51");
    expect(screen.getByText("Observing Alex Doe")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Help: Observing students" })).toHaveAttribute(
      "href",
      "/help/observing-students",
    );
  });

  it("shows a student picker when several students are available", async () => {
    stubFetch();
    render(
      <MemoryRouter initialEntries={["/observer/courses/1"]}>
        <Routes>
          <Route path="/observer/courses/:courseId" element={<ObserverCoursePickerPage />} />
        </Routes>
      </MemoryRouter>,
    );
    expect(await screen.findByRole("heading", { name: "Biology 101" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Alex Doe/ })).toHaveAttribute(
      "href",
      "/observer/courses/1/students/51",
    );
    expect(screen.getByRole("link", { name: /Blake Doe/ })).toHaveAttribute(
      "href",
      "/observer/courses/1/students/52",
    );
  });

  it("shows the read-only banner, carries the target into API reads, and switches students", async () => {
    const requests = stubFetch();
    function Probe() {
      const { courseId, enrollmentId } = useParams();
      useEffect(() => {
        if (courseId) void listLearnerExams(courseId);
      }, [courseId, enrollmentId]);
      return <div>Probe enrollment {enrollmentId}</div>;
    }
    render(
      <MemoryRouter initialEntries={["/observer/courses/1/students/51"]}>
        <Routes>
          <Route path="/observer/courses/:courseId/students/:enrollmentId" element={<ObserverStudentLayout />}>
            <Route index element={<Probe />} />
          </Route>
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("Probe enrollment 51")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Observing Alex Doe — read-only" })).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Help: what observers cannot do in Observing students" }),
    ).toHaveAttribute("href", "/help/observing-students#what-you-cannot-do");
    await waitFor(() =>
      expect(
        requests.some(
          (row) => row.url === "/api/v1/learner/courses/1/exams/?observed_enrollment=51",
        ),
      ).toBe(true),
    );

    await userEvent.selectOptions(screen.getByLabelText("Switch observed student"), "52");
    expect(await screen.findByText("Probe enrollment 52")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Observing Blake Doe — read-only" })).toBeInTheDocument();
    await waitFor(() =>
      expect(
        requests.some(
          (row) => row.url === "/api/v1/learner/courses/1/exams/?observed_enrollment=52",
        ),
      ).toBe(true),
    );
  });
});
