import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { QuizQuestionNode, QuizStaffResponse } from "../api/client";
import { QuizResponseValue } from "./QuizResponseValue";

const NODE: QuizQuestionNode = {
  id: 1,
  parent_id: null,
  position: 0,
  depth: 0,
  title: "Question",
  body: "",
  kind: "leaf",
  question_type: "file_upload",
  selection_mode: null,
  randomize_options: false,
  allowed_file_types: null,
  points: "4.00",
  expected: null,
  options: [],
  match_items: [],
};

describe("QuizResponseValue", () => {
  it("marks long unbroken upload filenames as wrappable for narrow reflow", () => {
    const filename = `labreportfinaldraft${"x".repeat(150)}.pdf`;
    const response: QuizStaffResponse = {
      question_id: 1,
      revision: 1,
      payload: {},
      file: {
        url: "/api/v1/courses/c1/quizzes/7/attempts/9/responses/1/file/",
        filename,
        content_type: "application/pdf",
        size: 1024,
      },
    };
    render(<QuizResponseValue node={NODE} response={response} />);

    const link = screen.getByRole("link", { name: new RegExp("labreportfinaldraft") });
    expect(link.closest("p")?.className).toContain("[overflow-wrap:anywhere]");
    expect(filename.length).toBeGreaterThan(150);
  });
});
