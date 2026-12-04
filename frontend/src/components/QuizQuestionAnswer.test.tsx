import { describe, expect, it } from "vitest";

import type { LearnerQuizQuestionNode, LearnerQuizSavedResponse } from "../api/client";
import {
  draftFromSaved,
  initialAnswerDraft,
  payloadFromDraft,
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
});
