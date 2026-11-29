import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { describe, expect, it } from "vitest";

import { LearnerCourseworkRedirect } from "./LearnerCourseworkRedirect";

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{`${location.pathname}${location.search}`}</output>;
}

describe("LearnerCourseworkRedirect", () => {
  it("redirects the retired coursework route to the homepage course tab", async () => {
    render(
      <MemoryRouter initialEntries={["/learner/courses/c1/code-projects"]}>
        <Routes>
          <Route
            path="/learner/courses/:courseId/code-projects"
            element={<LearnerCourseworkRedirect />}
          />
          <Route
            path="/"
            element={
              <>
                <div>homepage</div>
                <LocationProbe />
              </>
            }
          />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("homepage")).toBeInTheDocument();
    expect(screen.getByTestId("location")).toHaveTextContent("/?course=c1");
  });
});
