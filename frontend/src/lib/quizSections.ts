import type { LearnerQuizQuestionNode } from "../api/client";

/**
 * One page of a group-paginated quiz (``paginate_by_group``).
 *
 * Pages follow the flat depth-first outline: each top-level group
 * becomes a page containing its whole subtree (questions and nested
 * groups) plus any ungrouped leaf questions that immediately follow
 * it — ungrouped questions belong to the page of the group preceding
 * them. Only a leading run of ungrouped questions (before the first
 * group) gets a page of its own; with no groups at all the whole
 * quiz is a single ungrouped page.
 */
export interface QuizSection {
  key: string;
  /** Top-level group node backing this page, or null for ungrouped runs. */
  group: LearnerQuizQuestionNode | null;
  /** Heading for standalone ungrouped pages. */
  title: string;
  /**
   * Short label for the section nav. The standalone ungrouped page
   * (a leading run before the first group) is labeled "Start".
   */
  label: string;
  /**
   * Outline nodes rendered on this page. Group pages exclude the
   * group header itself (the page renders its title/body); nested
   * groups and leaves keep their document order.
   */
  nodes: LearnerQuizQuestionNode[];
  /**
   * Ungrouped leaf questions trailing this group page — they render
   * after the group's own content under an "Ungrouped questions"
   * subheading. Always empty on standalone ungrouped pages.
   */
  ungroupedTail: LearnerQuizQuestionNode[];
}

export function buildQuizSections(
  questions: LearnerQuizQuestionNode[],
): QuizSection[] {
  const sections: QuizSection[] = [];
  let run: LearnerQuizQuestionNode[] = [];
  const attachRun = () => {
    if (run.length === 0) return;
    const last = sections[sections.length - 1];
    if (last !== undefined && last.group !== null) {
      // Ungrouped questions belong to the page of the group before them.
      last.ungroupedTail.push(...run);
    } else {
      // Leading run (or a quiz with no groups): standalone page.
      sections.push({
        key: `ungrouped-${sections.length}`,
        group: null,
        title: "Ungrouped questions",
        // The only standalone ungrouped page is the leading run —
        // later runs ride on the preceding group's page.
        label: "Start",
        nodes: run,
        ungroupedTail: [],
      });
    }
    run = [];
  };
  for (let i = 0; i < questions.length; i += 1) {
    const node = questions[i];
    if (node.kind === "group" && node.parent_id === null) {
      attachRun();
      // Preorder: the group's whole subtree is the run of following
      // nodes deeper than the group itself.
      const members: LearnerQuizQuestionNode[] = [];
      let j = i + 1;
      while (j < questions.length && questions[j].depth > node.depth) {
        members.push(questions[j]);
        j += 1;
      }
      sections.push({
        key: `group-${node.id}`,
        group: node,
        title: node.title,
        label: node.title,
        nodes: members,
        ungroupedTail: [],
      });
      i = j - 1;
    } else {
      run.push(node);
    }
  }
  attachRun();
  return sections;
}
