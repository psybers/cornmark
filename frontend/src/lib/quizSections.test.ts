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
  });

  it("splits top-level groups from contiguous ungrouped runs", () => {
    // leaf, groupA(Q+nested group+Q), leaf, groupB(Q)
    const questions = [
      leaf(1),
      group(10),
      leaf(11, 1, 10),
      group(12, 1, 10),
      leaf(13, 2, 12),
      leaf(2),
      group(20),
      leaf(21, 1, 20),
    ];
    const sections = buildQuizSections(questions);
    expect(sections.map((s) => s.key)).toEqual([
      "ungrouped-0",
      "group-10",
      "ungrouped-2",
      "group-20",
    ]);
    // Group pages carry their whole subtree, minus the header node.
    expect(sections[1].nodes.map((n) => n.id)).toEqual([11, 12, 13]);
    expect(sections[3].nodes.map((n) => n.id)).toEqual([21]);
    // Runs keep document order; labels disambiguate repeated titles.
    expect(sections[0].label).toBe("Before Q10");
    expect(sections[2].label).toBe("Between Q10 and Q20");
  });

  it("labels trailing and leading runs relative to their group", () => {
    const questions = [group(10, 0, null), leaf(11, 1, 10), leaf(1), leaf(2)];
    // group title defaults to Q10 via the leaf() spread
    const sections = buildQuizSections(questions);
    expect(sections).toHaveLength(2);
    expect(sections[1].label).toBe("After Q10");
    expect(sections[1].nodes.map((n) => n.id)).toEqual([1, 2]);
  });

  it("keeps a group with no questions as its own (empty) page", () => {
    const sections = buildQuizSections([group(10), leaf(1)]);
    expect(sections).toHaveLength(2);
    expect(sections[0].nodes).toEqual([]);
    expect(sections[1].nodes.map((n) => n.id)).toEqual([1]);
  });
});
