import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router";
import { describe, expect, it } from "vitest";

import { JoinCoursePage } from "./JoinCoursePage";

describe("JoinCoursePage", () => {
  it("focuses the invite code field on /join", () => {
    render(
      <MemoryRouter initialEntries={["/join"]}>
        <Routes>
          <Route path="/join" element={<JoinCoursePage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(screen.getByLabelText("Invite code or link")).toHaveFocus();
  });
});
