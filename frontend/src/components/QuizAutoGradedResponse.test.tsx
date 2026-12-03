import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type {
  QuizQuestionNode,
  QuizStaffAnswerFeedback,
  QuizStaffResponse,
} from "../api/client";
import { QuizAutoGradedResponse } from "./QuizAutoGradedResponse";

const BASE_NODE: QuizQuestionNode = {
  id: 1,
  parent_id: null,
  position: 0,
  depth: 0,
  title: "Question",
  body: "",
  kind: "leaf",
  question_type: "short_answer",
  selection_mode: null,
  randomize_options: false,
  points: "4.00",
  expected: null,
  options: [],
  match_items: [],
};

function node(overrides: Partial<QuizQuestionNode>): QuizQuestionNode {
  return { ...BASE_NODE, ...overrides };
}

function response(payload: Record<string, unknown>): QuizStaffResponse {
  return { question_id: 1, revision: 1, payload, file: null };
}

function option(
  id: number,
  text: string,
  isCorrect = false,
): QuizQuestionNode["options"][number] {
  return {
    id,
    public_id: `00000000-0000-4000-8000-${String(id).padStart(12, "0")}`,
    position: id,
    text,
    is_correct: isCorrect,
  };
}

describe("QuizAutoGradedResponse", () => {
  it("marks a scalar answer incorrect and shows the accepted key", () => {
    const feedback: QuizStaffAnswerFeedback = {
      question_type: "short_answer",
      status: "incorrect",
      answered: true,
      details: {
        accepted: ["water"],
        regex: null,
        strip_spaces: true,
        lowercase: true,
      },
    };
    render(
      <QuizAutoGradedResponse
        node={node({ question_type: "short_answer" })}
        response={response({ text: "salt" })}
        feedback={feedback}
      />,
    );

    expect(screen.getByText("Incorrect")).toBeInTheDocument();
    expect(screen.getByText("salt")).toBeInTheDocument();
    expect(screen.getByText("Accepted answers: water")).toBeInTheDocument();
  });

  it("marks multiple-choice selections, misses, and the answer key", () => {
    const q = node({
      question_type: "multiple_choice",
      selection_mode: "multi",
      options: [
        option(11, "Alpha", true),
        option(12, "Beta", true),
        option(13, "Gamma"),
        option(14, "Delta"),
      ],
    });
    const feedback: QuizStaffAnswerFeedback = {
      question_type: "multiple_choice",
      status: "partial",
      answered: true,
      details: {
        options: [
          { id: 11, selected: true, correct: true },
          { id: 12, selected: false, correct: true },
          { id: 13, selected: true, correct: false },
          { id: 14, selected: false, correct: false },
        ],
      },
    };
    render(
      <QuizAutoGradedResponse
        node={q}
        response={response({ option_ids: [11, 13] })}
        feedback={feedback}
      />,
    );

    expect(screen.getByText("Partially correct")).toBeInTheDocument();
    expect(screen.getByText("selected correct option")).toBeInTheDocument();
    expect(screen.getByText("selected incorrect option")).toBeInTheDocument();
    expect(screen.getByText("correct option not selected")).toBeInTheDocument();
    expect(screen.getByText("incorrect option not selected")).toBeInTheDocument();
    expect(screen.getByText("Alpha; Beta")).toBeInTheDocument();
  });

  it("marks ordering positions and shows the correct order", () => {
    const q = node({
      question_type: "ordering",
      options: [option(21, "One"), option(22, "Two"), option(23, "Three")],
    });
    const feedback: QuizStaffAnswerFeedback = {
      question_type: "ordering",
      status: "partial",
      answered: true,
      details: {
        submitted_ids: [21, 23, 22],
        correct_ids: [21, 22, 23],
      },
    };
    render(
      <QuizAutoGradedResponse
        node={q}
        response={response({ option_ids: [21, 23, 22] })}
        feedback={feedback}
      />,
    );

    expect(screen.getByText("correct position")).toBeInTheDocument();
    expect(screen.getAllByText(/incorrect position/)).toHaveLength(2);
    expect(screen.getByText("Correct order")).toBeInTheDocument();
    expect(screen.getByText("3. Two")).toBeInTheDocument();
  });

  it("marks matching pairs and reveals the correct right value", () => {
    const q = node({
      question_type: "matching",
      match_items: [
        { id: 31, position: 0, left: "Mitochondria", right: "Powerhouse" },
        { id: 32, position: 1, left: "Nucleus", right: "Control center" },
      ],
    });
    const feedback: QuizStaffAnswerFeedback = {
      question_type: "matching",
      status: "partial",
      answered: true,
      details: {
        pairs: [
          {
            left_id: 31,
            submitted_right: "Powerhouse",
            correct_right: "Powerhouse",
            correct: true,
          },
          {
            left_id: 32,
            submitted_right: "Wrong",
            correct_right: "Control center",
            correct: false,
          },
        ],
      },
    };
    render(
      <QuizAutoGradedResponse
        node={q}
        response={response({
          matches: { "31": "Powerhouse", "32": "Wrong" },
        })}
        feedback={feedback}
      />,
    );

    expect(screen.getByText("correct match")).toBeInTheDocument();
    expect(screen.getByText(/incorrect match/)).toBeInTheDocument();
    expect(screen.getByText("Correct: Control center")).toBeInTheDocument();
    expect(screen.getByText("Nucleus → Control center")).toBeInTheDocument();
  });

  it("shows the key for an unanswered auto-graded question", () => {
    const feedback: QuizStaffAnswerFeedback = {
      question_type: "true_false",
      status: "unanswered",
      answered: false,
      details: { answer: true },
    };
    render(
      <QuizAutoGradedResponse
        node={node({ question_type: "true_false" })}
        response={undefined}
        feedback={feedback}
      />,
    );

    expect(screen.getByText("No answer")).toBeInTheDocument();
    expect(screen.getByText("No answer submitted")).toBeInTheDocument();
    expect(screen.getByText("True")).toBeInTheDocument();
  });

  it("omits a zero numeric tolerance from the answer key", () => {
    const feedback: QuizStaffAnswerFeedback = {
      question_type: "numeric",
      status: "correct",
      answered: true,
      details: { value: "42", tolerance: "0" },
    };
    render(
      <QuizAutoGradedResponse
        node={node({ question_type: "numeric" })}
        response={response({ value: "42" })}
        feedback={feedback}
      />,
    );

    expect(screen.getAllByText("42")).toHaveLength(2);
    expect(screen.queryByText(/±/)).not.toBeInTheDocument();
  });

  it("falls back to the plain response renderer without feedback", () => {
    render(
      <QuizAutoGradedResponse
        node={node({ question_type: "essay" })}
        response={response({ text: "A written answer" })}
        feedback={undefined}
      />,
    );

    expect(screen.getByText("A written answer")).toBeInTheDocument();
    expect(screen.queryByText("Correct answer")).not.toBeInTheDocument();
  });
});
