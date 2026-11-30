import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type {
  LearnerQuizCorrectAnswer,
  LearnerQuizQuestionNode,
} from "../api/client";
import { QuizCorrectAnswer } from "./QuizCorrectAnswer";

const BASE_NODE: LearnerQuizQuestionNode = {
  id: 1,
  parent_id: null,
  position: 0,
  title: "Question",
  body: "",
  kind: "leaf",
  depth: 0,
  question_type: null,
  selection_mode: null,
  randomize_options: false,
  options: [],
  match_lefts: [],
  match_rights: [],
};

function node(overrides: Partial<LearnerQuizQuestionNode>): LearnerQuizQuestionNode {
  return { ...BASE_NODE, ...overrides };
}

describe("QuizCorrectAnswer", () => {
  it("renders text-style answer keys", () => {
    render(
      <>
        <QuizCorrectAnswer
          node={node({ question_type: "short_answer" })}
          answer={{
            question_type: "short_answer",
            accepted: ["water", "H2O"],
            strip_spaces: false,
            lowercase: false,
            regex: null,
          }}
        />
        <QuizCorrectAnswer
          node={node({ id: 2, question_type: "numeric" })}
          answer={{ question_type: "numeric", value: "3.5", tolerance: "0.5" }}
        />
        <QuizCorrectAnswer
          node={node({ id: 3, question_type: "true_false" })}
          answer={{ question_type: "true_false", answer: true }}
        />
      </>,
    );

    expect(screen.getByText("Accepted answers: water, H2O")).toBeInTheDocument();
    expect(screen.getByText("3.5 (±0.5)")).toBeInTheDocument();
    expect(screen.getByText("True")).toBeInTheDocument();
    expect(screen.getAllByText("Correct answer")).toHaveLength(3);
  });

  it("renders option answer keys using learner-facing option ids", () => {
    const mcNode = node({
      question_type: "multiple_choice",
      selection_mode: "single",
      options: [
        { id: "opt-a", text: "Alpha" },
        { id: "opt-b", text: "Beta" },
      ],
    });
    const orderingNode = node({
      id: 2,
      question_type: "ordering",
      options: [
        { id: "opt-1", text: "One" },
        { id: "opt-2", text: "Two" },
        { id: "opt-3", text: "Three" },
      ],
    });
    render(
      <>
        <QuizCorrectAnswer
          node={mcNode}
          answer={{ question_type: "multiple_choice", option_ids: ["opt-b"] }}
        />
        <QuizCorrectAnswer
          node={orderingNode}
          answer={{ question_type: "ordering", option_ids: ["opt-3", "opt-1", "opt-2"] }}
        />
      </>,
    );

    expect(screen.getByText("Beta")).toBeInTheDocument();
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Three",
      "One",
      "Two",
    ]);
  });

  it("renders matching answer keys as left-to-right pairs", () => {
    const matchingNode = node({
      question_type: "matching",
      match_lefts: [
        { id: 21, text: "Mitochondria" },
        { id: 22, text: "Nucleus" },
      ],
      match_rights: ["Powerhouse", "Control center"],
    });
    const answer: LearnerQuizCorrectAnswer = {
      question_type: "matching",
      matches: { "21": "Powerhouse", "22": "Control center" },
    };
    render(<QuizCorrectAnswer node={matchingNode} answer={answer} />);

    expect(screen.getByText("Mitochondria → Powerhouse")).toBeInTheDocument();
    expect(screen.getByText("Nucleus → Control center")).toBeInTheDocument();
  });

  it("renders nothing for manual-only or mismatched answers", () => {
    const { container } = render(
      <QuizCorrectAnswer
        node={node({ question_type: "essay" })}
        answer={undefined}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});
