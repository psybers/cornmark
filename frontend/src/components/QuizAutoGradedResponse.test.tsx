import { render, screen } from "@testing-library/react";
import type { ReactElement } from "react";
import { describe, expect, it } from "vitest";

import type {
  LearnerQuizAnswerFeedback,
  LearnerQuizQuestionNode,
  QuizQuestionNode,
  QuizStaffAnswerFeedback,
  QuizStaffResponse,
} from "../api/client";
import {
  QuizAutoGradedResponse,
  QuizLearnerAutoGradedResponse,
} from "./QuizAutoGradedResponse";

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
  allowed_file_types: null,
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
        regex_enabled: false,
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

  it("marks long unbroken scalar answers as wrappable for narrow reflow", () => {
    const longAnswer = `longunbrokenresponsetoken${"0123456789".repeat(20)}`;
    const feedback: QuizStaffAnswerFeedback = {
      question_type: "short_answer",
      status: "incorrect",
      answered: true,
      details: {
        accepted: ["water"],
        regex_enabled: false,
        strip_spaces: false,
        lowercase: false,
      },
    };
    render(
      <QuizAutoGradedResponse
        node={node({ question_type: "short_answer" })}
        response={response({ text: longAnswer })}
        feedback={feedback}
      />,
    );

    const answer = screen.getByText(longAnswer);
    expect(answer.parentElement?.className).toContain("[overflow-wrap:anywhere]");
  });

  it("marks long unbroken multiple-choice option text as wrappable", () => {
    const longOption = `unbrokenoptiontext${"x".repeat(150)}`;
    const q = node({
      question_type: "multiple_choice",
      selection_mode: "single",
      options: [option(11, longOption, true), option(12, "Beta")],
    });
    const feedback: QuizStaffAnswerFeedback = {
      question_type: "multiple_choice",
      status: "correct",
      answered: true,
      details: {
        options: [
          { id: 11, selected: true, correct: true },
          { id: 12, selected: false, correct: false },
        ],
      },
    };
    render(
      <QuizAutoGradedResponse
        node={q}
        response={response({ option_ids: [11] })}
        feedback={feedback}
      />,
    );

    const text = screen
      .getAllByText(longOption)
      .find((el) => el.tagName === "SPAN")!;
    expect(text.className).toContain("min-w-0");
    expect(text.closest("ul")?.className).toContain("[overflow-wrap:anywhere]");
  });

  it("marks long unbroken ordering option text as wrappable", () => {
    const longOption = `unbrokenorderingtext${"x".repeat(150)}`;
    const q = node({
      question_type: "ordering",
      options: [option(21, longOption), option(22, "Two")],
    });
    const feedback: QuizStaffAnswerFeedback = {
      question_type: "ordering",
      status: "incorrect",
      answered: true,
      details: { submitted_ids: [21, 22], correct_ids: [22, 21] },
    };
    render(
      <QuizAutoGradedResponse
        node={q}
        response={response({ option_ids: [21, 22] })}
        feedback={feedback}
      />,
    );

    const text = screen.getByText(`1. ${longOption}`);
    expect(text.className).toContain("min-w-0");
    const wrapRoot = text.closest("div[class*='overflow-wrap']");
    expect(wrapRoot).not.toBeNull();
  });

  it("marks long unbroken matching text as wrappable", () => {
    const longLeft = `unbrokenmatchinglefttext${"x".repeat(150)}`;
    const q = node({
      question_type: "matching",
      match_items: [{ id: 31, position: 0, left: longLeft, right: "right one" }],
    });
    const feedback: QuizStaffAnswerFeedback = {
      question_type: "matching",
      status: "incorrect",
      answered: true,
      details: {
        pairs: [
          {
            left_id: 31,
            submitted_right: "wrong",
            correct_right: "right one",
            correct: false,
          },
        ],
      },
    };
    const { container } = render(
      <QuizAutoGradedResponse
        node={q}
        response={response({ matches: { "31": "wrong" } })}
        feedback={feedback}
      />,
    );

    expect(
      screen.getAllByText(new RegExp(longLeft.slice(0, 40))).length,
    ).toBeGreaterThan(0);
    expect(container.querySelector("ul")?.className).toContain("[overflow-wrap:anywhere]");
  });

  it("shows regex answer patterns for a short-answer key", () => {
    const feedback: QuizStaffAnswerFeedback = {
      question_type: "short_answer",
      status: "incorrect",
      answered: true,
      details: {
        accepted: ["^w.*$", "^h2o$"],
        regex_enabled: true,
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
    expect(screen.getByText("Matching patterns:")).toBeInTheDocument();
    expect(screen.getByText("^w.*$")).toBeInTheDocument();
    expect(screen.getByText("^h2o$")).toBeInTheDocument();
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

const LEARNER_BASE_NODE: LearnerQuizQuestionNode = {
  id: 1,
  parent_id: null,
  position: 0,
  title: "Question",
  body: "",
  kind: "leaf",
  depth: 0,
  question_type: "multiple_choice",
  selection_mode: "single",
  randomize_options: false,
  allowed_file_types: null,
  options: [],
  match_lefts: [],
  match_rights: [],
};

function learnerNode(
  overrides: Partial<LearnerQuizQuestionNode>,
): LearnerQuizQuestionNode {
  return { ...LEARNER_BASE_NODE, ...overrides };
}

function learnerOption(id: string, text: string) {
  return { id, text };
}

const LEARNER_TITLE_ID = "learner-question-title";

function renderLearnerWithHeading(ui: ReactElement) {
  return render(
    <>
      <h3 id={LEARNER_TITLE_ID}>Question</h3>
      {ui}
    </>,
  );
}

describe("QuizLearnerAutoGradedResponse", () => {
  it("marks multiple-choice options by public_id without a key block", () => {
    const q = learnerNode({
      body: "Use the diagram.",
      options: [
        learnerOption("opt-a", "Alpha"),
        learnerOption("opt-b", "Beta"),
        learnerOption("opt-c", "Gamma"),
      ],
    });
    const feedback: LearnerQuizAnswerFeedback = {
      question_type: "multiple_choice",
      status: "incorrect",
      answered: true,
      details: {
        options: [
          { id: "opt-a", selected: false, correct: true },
          { id: "opt-b", selected: true, correct: false },
          { id: "opt-c", selected: false, correct: false },
        ],
      },
    };
    renderLearnerWithHeading(
      <QuizLearnerAutoGradedResponse
        titleId={LEARNER_TITLE_ID}
        node={q}
        saved={{
          question_id: 1,
          revision: 1,
          payload: { option_ids: ["opt-b"] },
          has_file: false,
          file_filename: null,
        }}
        feedback={feedback}
      />,
    );

    const group = screen.getByRole("group", { name: "Question Graded answer" });
    expect(group).toHaveAttribute("aria-describedby", `${LEARNER_TITLE_ID}-body`);
    expect(document.getElementById(`${LEARNER_TITLE_ID}-body`)).toHaveTextContent(
      "Use the diagram.",
    );
    expect(screen.getByText("Incorrect")).toBeInTheDocument();
    expect(screen.getByText("correct option not selected")).toBeInTheDocument();
    expect(screen.getByText("selected incorrect option")).toBeInTheDocument();
    expect(screen.getByText("Alpha")).toBeInTheDocument();
    // The learner key is rendered separately by QuizCorrectAnswer.
    expect(screen.queryByText("Correct answer")).not.toBeInTheDocument();
    expect(screen.queryByText("Correct order")).not.toBeInTheDocument();
  });

  it("marks ordering positions by public_id without repeating the key", () => {
    const q = learnerNode({
      question_type: "ordering",
      selection_mode: null,
      options: [
        learnerOption("opt-1", "One"),
        learnerOption("opt-2", "Two"),
        learnerOption("opt-3", "Three"),
      ],
    });
    const feedback: LearnerQuizAnswerFeedback = {
      question_type: "ordering",
      status: "partial",
      answered: true,
      details: {
        submitted_ids: ["opt-1", "opt-3", "opt-2"],
        correct_ids: ["opt-1", "opt-2", "opt-3"],
      },
    };
    renderLearnerWithHeading(
      <QuizLearnerAutoGradedResponse
        titleId={LEARNER_TITLE_ID}
        node={q}
        saved={{
          question_id: 1,
          revision: 1,
          payload: { option_ids: ["opt-1", "opt-3", "opt-2"] },
          has_file: false,
          file_filename: null,
        }}
        feedback={feedback}
      />,
    );

    expect(screen.getByText("Partially correct")).toBeInTheDocument();
    expect(screen.getByText("correct position")).toBeInTheDocument();
    expect(screen.getAllByText(/incorrect position/)).toHaveLength(2);
    expect(screen.queryByText("Correct order")).not.toBeInTheDocument();
  });

  it("marks matching pairs using learner left ids", () => {
    const q = learnerNode({
      question_type: "matching",
      selection_mode: null,
      match_lefts: [
        { id: 31, text: "Mitochondria" },
        { id: 32, text: "Nucleus" },
      ],
      match_rights: ["Powerhouse", "Control center"],
    });
    const feedback: LearnerQuizAnswerFeedback = {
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
            submitted_right: "Powerhouse",
            correct_right: "Control center",
            correct: false,
          },
        ],
      },
    };
    renderLearnerWithHeading(
      <QuizLearnerAutoGradedResponse
        titleId={LEARNER_TITLE_ID}
        node={q}
        saved={{
          question_id: 1,
          revision: 1,
          payload: { matches: { "31": "Powerhouse", "32": "Powerhouse" } },
          has_file: false,
          file_filename: null,
        }}
        feedback={feedback}
      />,
    );

    expect(screen.getByText("correct match")).toBeInTheDocument();
    expect(screen.getByText(/incorrect match/)).toBeInTheDocument();
    expect(screen.getByText("Correct: Control center")).toBeInTheDocument();
    expect(screen.getByText("Nucleus → Powerhouse")).toBeInTheDocument();
  });

  it("shows the unanswered badge without answer markup", () => {
    const feedback: LearnerQuizAnswerFeedback = {
      question_type: "true_false",
      status: "unanswered",
      answered: false,
      details: { answer: true },
    };
    renderLearnerWithHeading(
      <QuizLearnerAutoGradedResponse
        titleId={LEARNER_TITLE_ID}
        node={learnerNode({ question_type: "true_false", selection_mode: null })}
        saved={undefined}
        feedback={feedback}
      />,
    );

    expect(screen.getByText("No answer")).toBeInTheDocument();
    expect(screen.getByText("No answer submitted")).toBeInTheDocument();
    expect(screen.queryByText("True")).not.toBeInTheDocument();
  });
});
