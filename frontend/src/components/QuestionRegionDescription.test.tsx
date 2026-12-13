import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { QuestionRegionDescription } from "./QuestionRegionDescription";

describe("QuestionRegionDescription", () => {
  it("exposes question title, page, and bounds for each region", () => {
    render(
      <QuestionRegionDescription
        questionTitle="Question 3: Photosynthesis"
        regions={[
          { page: 1, rect: [0.1, 0.25, 0.8, 0.4] },
          { page: 3, rect: [0, 0.5, 1, 0.5] },
        ]}
      />,
    );
    expect(
      screen.getByText(/Answer region for "Question 3: Photosynthesis" on page 2/),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/positioned approximately 10% across and 25% down the displayed page, spanning 80% of the page width and 40% of the page height/),
    ).toBeInTheDocument();
    expect(screen.getByText(/on page 4/)).toBeInTheDocument();
  });

  it("renders nothing when there are no regions", () => {
    const { container } = render(
      <QuestionRegionDescription questionTitle="Q" regions={[]} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("is visually hidden but present in the accessibility tree", () => {
    render(
      <QuestionRegionDescription
        questionTitle="Q"
        regions={[{ page: 0, rect: [0, 0, 1, 1] }]}
      />,
    );
    const el = screen.getByTestId("question-region-description");
    expect(el).toHaveClass("sr-only");
  });
});
