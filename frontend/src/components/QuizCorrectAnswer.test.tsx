import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type {
  LearnerQuizCorrectAnswer,
  LearnerQuizQuestionNode,
  QuizQuestionNode,
} from "../api/client";
import { QuizCorrectAnswer, QuizStaffCorrectAnswer } from "./QuizCorrectAnswer";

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
  allowed_file_types: null,
  options: [],
  match_lefts: [],
  match_rights: [],
};

function node(overrides: Partial<LearnerQuizQuestionNode>): LearnerQuizQuestionNode {
  return { ...BASE_NODE, ...overrides };
}

const BASE_STAFF_NODE: QuizQuestionNode = {
  id: 1,
  parent_id: null,
  position: 0,
  depth: 0,
  title: "Question",
  body: "",
  kind: "leaf",
  question_type: null,
  selection_mode: null,
  randomize_options: false,
  allowed_file_types: null,
  points: "1.00",
  expected: null,
  options: [],
  match_items: [],
};

function staffNode(overrides: Partial<QuizQuestionNode>): QuizQuestionNode {
  return { ...BASE_STAFF_NODE, ...overrides };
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
            regex_enabled: false,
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

  it("renders regex answer keys as matching patterns", () => {
    render(
      <QuizCorrectAnswer
        node={node({ question_type: "short_answer" })}
        answer={{
          question_type: "short_answer",
          accepted: ["^foo$", "^(?:bar|baz)$"],
          strip_spaces: false,
          lowercase: false,
          regex_enabled: true,
        }}
      />,
    );

    expect(screen.getByText("Matching patterns:")).toBeInTheDocument();
    expect(screen.getByText("^foo$")).toBeInTheDocument();
    expect(screen.getByText("^(?:bar|baz)$")).toBeInTheDocument();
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

  it("renders staff option answer keys using public option ids", () => {
    const mcNode = staffNode({
      question_type: "multiple_choice",
      selection_mode: "single",
      options: [
        {
          id: 1,
          public_id: "pub-a",
          position: 0,
          text: "Alpha",
          is_correct: false,
        },
        {
          id: 2,
          public_id: "pub-b",
          position: 1,
          text: "Beta",
          is_correct: true,
        },
      ],
    });
    const orderingNode = staffNode({
      id: 2,
      question_type: "ordering",
      options: [
        { id: 3, public_id: "pub-1", position: 0, text: "One", is_correct: false },
        { id: 4, public_id: "pub-2", position: 1, text: "Two", is_correct: false },
        { id: 5, public_id: "pub-3", position: 2, text: "Three", is_correct: false },
      ],
    });
    render(
      <>
        <QuizStaffCorrectAnswer
          question={mcNode}
          answer={{ question_type: "multiple_choice", option_ids: ["pub-b"] }}
        />
        <QuizStaffCorrectAnswer
          question={orderingNode}
          answer={{
            question_type: "ordering",
            option_ids: ["pub-3", "pub-1", "pub-2"],
          }}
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

  it("renders staff matching answer keys from match items", () => {
    const matchingNode = staffNode({
      question_type: "matching",
      match_items: [
        { id: 21, position: 0, left: "Mitochondria", right: "Powerhouse" },
        { id: 22, position: 1, left: "Nucleus", right: "Control center" },
      ],
    });
    render(
      <QuizStaffCorrectAnswer
        question={matchingNode}
        answer={{
          question_type: "matching",
          matches: { "21": "Powerhouse", "22": "Control center" },
        }}
      />,
    );

    expect(screen.getByText("Mitochondria → Powerhouse")).toBeInTheDocument();
    expect(screen.getByText("Nucleus → Control center")).toBeInTheDocument();
  });

  it("marks long unbroken regex keys as wrappable for narrow reflow", () => {
    const long = `^watermoleculebondingpattern${"x".repeat(150)}$`;
    const { container } = render(
      <QuizCorrectAnswer
        node={node({ question_type: "short_answer" })}
        answer={{
          question_type: "short_answer",
          accepted: [long],
          strip_spaces: false,
          lowercase: false,
          regex_enabled: true,
        }}
      />,
    );

    expect(screen.getByText(long)).toBeInTheDocument();
    expect((container.firstElementChild as HTMLElement).className).toContain(
      "[overflow-wrap:anywhere]",
    );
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
