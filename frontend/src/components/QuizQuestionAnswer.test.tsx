import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import type { ReactElement } from "react";
import { describe, expect, it } from "vitest";

import type { LearnerQuizQuestionNode, LearnerQuizSavedResponse } from "../api/client";
import {
  draftFromSaved,
  initialAnswerDraft,
  payloadFromDraft,
  QuizQuestionAnswer,
  type QuizAnswerDraft,
} from "./QuizQuestionAnswer";

const OPT_A = "11111111-1111-4111-8111-111111111111";
const OPT_B = "22222222-2222-4222-8222-222222222222";
const OPT_C = "33333333-3333-4333-8333-333333333333";

function node(overrides: Partial<LearnerQuizQuestionNode>): LearnerQuizQuestionNode {
  return {
    id: 1,
    parent_id: null,
    position: 0,
    title: "Q",
    body: "",
    kind: "leaf",
    depth: 0,
    question_type: "ordering",
    selection_mode: null,
    randomize_options: false,
    allowed_file_types: null,
    options: [
      { id: OPT_A, text: "First" },
      { id: OPT_B, text: "Second" },
      { id: OPT_C, text: "Third" },
    ],
    match_lefts: [],
    match_rights: [],
    ...overrides,
  };
}

function saved(payload: Record<string, unknown>): LearnerQuizSavedResponse {
  return { question_id: 1, revision: 0, payload, has_file: false, file_filename: null };
}

const TITLE_ID = "quiz-question-title";

function renderWithHeading(ui: ReactElement, title = "Question 1") {
  return render(
    <>
      <h3 id={TITLE_ID}>{title}</h3>
      {ui}
    </>,
  );
}

function renderAnswer(
  question: LearnerQuizQuestionNode,
  overrides: Partial<Parameters<typeof QuizQuestionAnswer>[0]> = {},
) {
  return renderWithHeading(
    <QuizQuestionAnswer
      node={question}
      titleId={TITLE_ID}
      saved={undefined}
      writable
      status="idle"
      draft={initialAnswerDraft(question)}
      onDraft={() => undefined}
      onFile={() => undefined}
      fileBusy={false}
      fileStatus="idle"
      courseId="1"
      quizId={2}
      {...overrides}
    />,
    question.title,
  );
}

describe("QuizQuestionAnswer accessibility semantics", () => {
  it("groups single-select options with the visible question title, task, and body", () => {
    const question = node({
      title: "Question 1",
      body: "Use the reaction equation.",
      question_type: "multiple_choice",
      selection_mode: "single",
      options: [
        { id: OPT_A, text: "Alpha" },
        { id: OPT_B, text: "Beta" },
      ],
    });
    renderAnswer(question, { draft: { optionIds: [] } });

    const group = screen.getByRole("group", {
      name: "Question 1 Select one answer.",
    });
    expect(group.tagName).toBe("FIELDSET");
    expect(group.querySelector("legend")).toHaveTextContent("Select one answer.");
    expect(group).toHaveAttribute("aria-describedby", `${TITLE_ID}-body`);
    expect(document.getElementById(`${TITLE_ID}-body`)).toHaveTextContent(
      "Use the reaction equation.",
    );
    expect(within(group).getByRole("radio", { name: "Alpha" })).toBeInTheDocument();
    expect(within(group).getByRole("radio", { name: "Beta" })).toBeInTheDocument();
  });

  it("labels the ordering editor as a task-oriented group", () => {
    const question = node({
      title: "Question 1",
      body: "Put the steps in chronological order.",
      question_type: "ordering",
    });
    renderAnswer(question);

    const group = screen.getByRole("group", {
      name: "Question 1 Arrange the items in order.",
    });
    expect(group).toHaveAttribute("aria-describedby", `${TITLE_ID}-body`);
    expect(
      within(group).getByRole("button", { name: "Move First down" }),
    ).toBeInTheDocument();
  });

  it("labels the matching editor as a task-oriented group", () => {
    const question = node({
      title: "Question 1",
      body: "Match each organelle to its function.",
      question_type: "matching",
      match_lefts: [
        { id: 1, text: "Mitochondria" },
        { id: 2, text: "Nucleus" },
      ],
      match_rights: ["Powerhouse", "Control center"],
    });
    renderAnswer(question, { draft: { matches: {} } });

    const group = screen.getByRole("group", {
      name: "Question 1 Choose a match for each item.",
    });
    expect(group).toHaveAttribute("aria-describedby", `${TITLE_ID}-body`);
    expect(
      within(group).getByRole("combobox", { name: "Match for Mitochondria" }),
    ).toBeInTheDocument();
  });

  it("groups true/false radios with the visible question title and task", () => {
    const question = node({
      title: "Question 1",
      body: "Decide whether the statement is correct.",
      question_type: "true_false",
      selection_mode: null,
      options: [],
    });
    renderAnswer(question, { draft: { answer: null } });

    const group = screen.getByRole("group", {
      name: "Question 1 Select true or false.",
    });
    expect(group.tagName).toBe("FIELDSET");
    expect(within(group).getByRole("radio", { name: "True" })).toBeInTheDocument();
    expect(within(group).getByRole("radio", { name: "False" })).toBeInTheDocument();
  });

  it("uses a select-all task label for multi-select questions", () => {
    const question = node({
      title: "Question 1",
      body: "Choose every correct response.",
      question_type: "multiple_choice",
      selection_mode: "multiple",
      options: [
        { id: OPT_A, text: "Alpha" },
        { id: OPT_B, text: "Beta" },
      ],
    });
    renderAnswer(question, { draft: { optionIds: [] } });

    const group = screen.getByRole("group", {
      name: "Question 1 Select all answers that apply.",
    });
    expect(within(group).getByRole("checkbox", { name: "Alpha" })).toBeInTheDocument();
    expect(within(group).getByRole("checkbox", { name: "Beta" })).toBeInTheDocument();
  });

  it("connects the essay editor textarea to the visible title, body, and autosave instructions", () => {
    const question = node({
      title: "Question 1",
      body: "Use complete sentences.",
      question_type: "essay",
      selection_mode: null,
      options: [],
    });
    renderAnswer(question, { draft: { text: "" } });

    const answer = screen.getByRole("textbox", { name: "Question 1" });
    expect(answer).toHaveAttribute(
      "aria-describedby",
      `${TITLE_ID}-body essay-1-markdown-hint`,
    );
    expect(answer).toHaveAccessibleDescription(
      "Use complete sentences. Press Enter for a new line. Answers save automatically as you type.",
    );
  });

  it("connects a scalar answer control to the visible title and body", () => {
    const question = node({
      title: "Question 1",
      body: "Round to two decimal places.",
      question_type: "short_answer",
      options: [],
    });
    renderAnswer(question, { draft: { text: "" } });

    const answer = screen.getByRole("textbox", { name: "Question 1" });
    expect(answer).toHaveAttribute("aria-describedby", `${TITLE_ID}-body`);
    expect(document.getElementById(`${TITLE_ID}-body`)).toHaveTextContent(
      "Round to two decimal places.",
    );
  });

  it("preserves the question-answer relationship in read-only review", () => {
    const question = node({
      title: "Question 1",
      body: "Explain your reasoning.",
      question_type: "short_answer",
      options: [],
    });
    renderAnswer(question, {
      writable: false,
      draft: { text: "Because the rate doubles." },
    });

    const group = screen.getByRole("group", { name: "Question 1 Answer" });
    expect(group).toHaveAttribute("aria-describedby", `${TITLE_ID}-body`);
    expect(within(group).getByText("Because the rate doubles.")).toBeInTheDocument();
    expect(document.getElementById(`${TITLE_ID}-body`)).toHaveTextContent(
      "Explain your reasoning.",
    );
  });

  it("renders preview file validation messages referenced by the input", () => {
    const question = node({
      title: "Question 1",
      body: "Upload your completed worksheet.",
      question_type: "file_upload",
      allowed_file_types: ["pdf"],
      options: [],
    });
    renderAnswer(question, {
      draft: { text: "" },
      fileStatus: "error",
      fileError: "Preview attachment failed.",
      preview: true,
    });

    const input = screen.getByLabelText("Choose file for Question 1");
    fireEvent.change(input, {
      target: { files: [new File(["png"], "diagram.png", { type: "image/png" })] },
    });

    expect(screen.getByText(/diagram\.png is not an accepted file type/)).toBeInTheDocument();
    expect(screen.getByText("Preview attachment failed.")).toBeInTheDocument();
    expect(input).toHaveAttribute(
      "aria-describedby",
      `${TITLE_ID}-body ${TITLE_ID}-file-types ${TITLE_ID}-file-rejection ${TITLE_ID}-upload-error`,
    );
  });

  it("groups file upload controls and associates accepted-type constraints", () => {
    const question = node({
      title: "Question 1",
      body: "Upload your completed worksheet.",
      question_type: "file_upload",
      allowed_file_types: ["pdf"],
      options: [],
    });
    renderAnswer(question, { draft: { text: "" } });

    const group = screen.getByRole("group", {
      name: "Question 1 Upload a file.",
    });
    expect(group).toHaveAttribute("aria-describedby", `${TITLE_ID}-body`);
    const input = screen.getByLabelText("Choose file for Question 1");
    expect(input).toHaveAttribute(
      "aria-describedby",
      `${TITLE_ID}-body ${TITLE_ID}-file-types`,
    );
    expect(document.getElementById(`${TITLE_ID}-file-types`)).toHaveTextContent(
      "Accepted files: PDF (.pdf). Maximum file size: 10 MiB.",
    );
  });

  it("rejects an oversized file locally and explains the limit before upload", () => {
    const question = node({
      title: "Question 1",
      question_type: "file_upload",
      allowed_file_types: ["pdf"],
      options: [],
    });
    const onFile = vi.fn();
    renderAnswer(question, { maxFileSizeBytes: 5, onFile });

    const input = screen.getByLabelText("Choose file for Question 1");
    expect(document.getElementById(`${TITLE_ID}-file-types`)).toHaveTextContent(
      "Maximum file size: 5 bytes",
    );
    fireEvent.change(input, {
      target: { files: [new File(["123456"], "answer.pdf", { type: "application/pdf" })] },
    });

    expect(screen.getByRole("alert")).toHaveTextContent(
      "answer.pdf is larger than the 5 bytes limit. Choose a smaller file.",
    );
    expect(onFile).not.toHaveBeenCalled();
  });

  it("announces autosave transitions in a polite live region", () => {
    const question = node({ question_type: "short_answer", options: [] });
    const { rerender } = render(
      <>
        <h3 id={TITLE_ID}>Question 1</h3>
        <QuizQuestionAnswer
          node={question}
          titleId={TITLE_ID}
          saved={undefined}
          writable
          status="saving"
          draft={{ text: "draft" }}
          onDraft={() => undefined}
          onFile={() => undefined}
          fileBusy={false}
          fileStatus="idle"
          courseId="1"
          quizId={2}
        />
      </>,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Saving…");

    rerender(
      <>
        <h3 id={TITLE_ID}>Question 1</h3>
        <QuizQuestionAnswer
          node={question}
          titleId={TITLE_ID}
          saved={undefined}
          writable
          status="saved"
          draft={{ text: "draft" }}
          onDraft={() => undefined}
          onFile={() => undefined}
          fileBusy={false}
          fileStatus="idle"
          courseId="1"
          quizId={2}
        />
      </>,
    );
    expect(screen.getByRole("status")).toHaveTextContent("Saved");
  });

  it("announces save failures, incomplete saves, and conflicts assertively", () => {
    const question = node({ question_type: "short_answer", options: [] });
    for (const [status, text] of [
      ["error", "Save failed — edit the answer to retry"],
      ["incomplete", "Incomplete — previous saved answer kept"],
      ["conflict", "This answer changed elsewhere"],
    ] as const) {
      const { unmount } = renderAnswer(question, {
        status,
        draft: { text: "draft" },
      });
      expect(screen.getByRole("alert")).toHaveTextContent(text);
      unmount();
    }
  });

  it("announces file-upload progress and completion through live regions", () => {
    const question = node({
      title: "Question 1",
      question_type: "file_upload",
      allowed_file_types: ["pdf"],
      options: [],
    });
    renderAnswer(question, {
      draft: { text: "" },
      fileBusy: true,
      fileStatus: "saving",
    });
    const statuses = screen.getAllByRole("status");
    expect(statuses.map((el) => el.textContent)).toEqual(
      expect.arrayContaining([expect.stringContaining("Uploading…")]),
    );
    expect(statuses.map((el) => el.textContent)).toEqual(
      expect.arrayContaining([expect.stringContaining("Saving…")]),
    );
  });

  it("announces file rejections and upload failures assertively", () => {
    const question = node({
      title: "Question 1",
      question_type: "file_upload",
      allowed_file_types: ["pdf"],
      options: [],
    });
    renderAnswer(question, {
      draft: { text: "" },
      fileStatus: "error",
      fileError: "Upload failed — try again.",
    });
    expect(screen.getByRole("alert")).toHaveTextContent("Upload failed — try again.");

    const input = screen.getByLabelText("Choose file for Question 1");
    fireEvent.change(input, {
      target: { files: [new File(["png"], "diagram.png", { type: "image/png" })] },
    });
    const alerts = screen.getAllByRole("alert");
    expect(alerts.map((el) => el.textContent)).toEqual(
      expect.arrayContaining([expect.stringContaining("is not an accepted file type")]),
    );
  });
});

describe("QuizQuestionAnswer option public ids", () => {
  it("seeds ordering drafts with the (shuffled) option order", () => {
    const draft = initialAnswerDraft(node({}));
    expect(draft).toEqual({ optionIds: [OPT_A, OPT_B, OPT_C] });
  });

  it("restores saved option_ids as strings", () => {
    const draft = draftFromSaved(node({}), saved({ option_ids: [OPT_C, OPT_A, OPT_B] }));
    expect(draft).toEqual({ optionIds: [OPT_C, OPT_A, OPT_B] });
  });

  it("builds ordering payloads from the draft order", () => {
    const ordering = node({});
    const draft: QuizAnswerDraft = { optionIds: [OPT_B, OPT_C, OPT_A] };
    expect(payloadFromDraft(ordering, draft)).toEqual({
      option_ids: [OPT_B, OPT_C, OPT_A],
    });
  });

  it("rejects incomplete ordering drafts", () => {
    const ordering = node({});
    expect(payloadFromDraft(ordering, { optionIds: [OPT_A, OPT_B] })).toBeNull();
    expect(payloadFromDraft(ordering, { optionIds: [OPT_A, OPT_A, OPT_B] })).toBeNull();
  });

  it("builds select-one MC payloads with a single public id", () => {
    const mc = node({
      question_type: "multiple_choice",
      selection_mode: "single",
      options: [
        { id: OPT_A, text: "A" },
        { id: OPT_B, text: "B" },
      ],
    });
    expect(payloadFromDraft(mc, { optionIds: [OPT_B] })).toEqual({ option_ids: [OPT_B] });
    expect(payloadFromDraft(mc, { optionIds: [] })).toBeNull();
    expect(payloadFromDraft(mc, { optionIds: [OPT_A, OPT_B] })).toBeNull();
  });

  it("moves focus into the conflict panel when it enters the loading state", async () => {
    function Harness() {
      const [loading, setLoading] = useState(false);
      return (
        <>
          <h3 id={TITLE_ID}>Q</h3>
          <QuizQuestionAnswer
            node={node({ question_type: "essay", options: [] })}
            titleId={TITLE_ID}
            saved={undefined}
            writable
            status="conflict"
            draft={initialAnswerDraft(node({ question_type: "essay", options: [] }))}
            onDraft={() => undefined}
            onFile={() => undefined}
            fileBusy={false}
            fileStatus="idle"
            courseId="1"
            quizId={2}
            conflictRecovery={{
              loading,
              error: loading ? null : "Could not fetch the saved answer.",
              localAnswer: "my local answer",
              savedAnswer: "",
              canReplace: true,
              onUseSaved: () => true,
              onReplaceWithLocal: () => true,
              onRetry: () => setLoading(true),
            }}
          />
        </>
      );
    }
    render(<Harness />);

    const retry = screen.getByRole("button", { name: "Retry fetching saved answer" });
    await userEvent.click(retry);

    const region = screen.getByRole("region", { name: "Resolve changed answer for Q" });
    expect(screen.queryByRole("button", { name: "Retry fetching saved answer" })).not.toBeInTheDocument();
    expect(region).toHaveFocus();
  });
});

