import { describe, expect, it } from "vitest";

import type { LearnerQuizQuestionNode } from "../api/client";
import { buildQuizSections } from "./quizSections";

function leaf(id: number, depth = 0, parent_id: number | null = null): LearnerQuizQuestionNode {
  return {
    id,
    parent_id,
    position: id,
    title: `Q${id}`,
    body: "",
    kind: "leaf",
    depth,
    question_type: "short_answer",
    selection_mode: null,
    randomize_options: false,
    allowed_file_types: null,
    options: [],
    match_lefts: [],
    match_rights: [],
  };
}

function group(id: number, depth = 0, parent_id: number | null = null): LearnerQuizQuestionNode {
  return {
    ...leaf(id, depth, parent_id),
    kind: "group",
    question_type: null,
  };
}

describe("buildQuizSections", () => {
  it("returns no sections for an empty outline", () => {
    expect(buildQuizSections([])).toEqual([]);
  });

  it("makes the whole quiz one page when there are no groups", () => {
    const sections = buildQuizSections([leaf(1), leaf(2)]);
    expect(sections).toHaveLength(1);
    expect(sections[0].group).toBeNull();
    expect(sections[0].nodes.map((n) => n.id)).toEqual([1, 2]);
    expect(sections[0].ungroupedTail).toEqual([]);
  });

  it("attaches ungrouped runs to the preceding group's page", () => {
    // Group1, Group2, ungrouped, Group3, ungrouped → 3 pages.
    const questions = [
      group(10),
      leaf(11, 1, 10),
      group(20),
      leaf(21, 1, 20),
      leaf(1),
      leaf(2),
      group(30),
      leaf(31, 1, 30),
      leaf(3),
    ];
    const sections = buildQuizSections(questions);
    expect(sections.map((s) => s.key)).toEqual(["group-10", "group-20", "group-30"]);
    expect(sections[0].ungroupedTail).toEqual([]);
    expect(sections[1].ungroupedTail.map((n) => n.id)).toEqual([1, 2]);
    expect(sections[2].ungroupedTail.map((n) => n.id)).toEqual([3]);
  });

  it("gives a leading ungrouped run its own page", () => {
    const questions = [leaf(1), leaf(2), group(10), leaf(11, 1, 10), leaf(3)];
    const sections = buildQuizSections(questions);
    expect(sections.map((s) => s.key)).toEqual(["ungrouped-0", "group-10"]);
    expect(sections[0].group).toBeNull();
    expect(sections[0].nodes.map((n) => n.id)).toEqual([1, 2]);
    expect(sections[0].label).toBe("Start");
    expect(sections[1].ungroupedTail.map((n) => n.id)).toEqual([3]);
  });

  it("splits nested subtrees out of group pages correctly", () => {
    // leaf, groupA(Q+nested group+Q), leaf, groupB(Q), trailing leaf
    const questions = [
      leaf(1),
      group(10),
      leaf(11, 1, 10),
      group(12, 1, 10),
      leaf(13, 2, 12),
      leaf(2),
      group(20),
      leaf(21, 1, 20),
      leaf(3),
    ];
    const sections = buildQuizSections(questions);
    expect(sections.map((s) => s.key)).toEqual(["ungrouped-0", "group-10", "group-20"]);
    expect(sections[1].nodes.map((n) => n.id)).toEqual([11, 12, 13]);
    expect(sections[1].ungroupedTail.map((n) => n.id)).toEqual([2]);
    expect(sections[2].nodes.map((n) => n.id)).toEqual([21]);
    expect(sections[2].ungroupedTail.map((n) => n.id)).toEqual([3]);
  });

  it("keeps a group with no questions as its own (empty) page", () => {
    const sections = buildQuizSections([group(10), leaf(1)]);
    expect(sections).toHaveLength(1);
    expect(sections[0].nodes).toEqual([]);
    expect(sections[0].ungroupedTail.map((n) => n.id)).toEqual([1]);
  });
});
