import type { LearnerQuizQuestionNode } from "../api/client";

/**
 * One page of a group-paginated quiz (``paginate_by_group``).
 *
 * Pages follow the flat depth-first outline: each top-level group
 * becomes a page containing its whole subtree (questions and nested
 * groups), and each contiguous run of top-level (ungrouped) leaf
 * questions becomes a page of its own. With no groups at all the
 * whole quiz is a single ungrouped page.
 */
export interface QuizSection {
  key: string;
  /** Top-level group node backing this page, or null for ungrouped runs. */
  group: LearnerQuizQuestionNode | null;
  /** Heading for ungrouped runs. */
  title: string;
  /**
   * Short label for the section nav. Ungrouped runs all share the
   * "Ungrouped questions" title, so their labels name the neighboring
   * groups instead ("Before Section A", "After Section B", …).
   */
  label: string;
  /**
   * Outline nodes rendered on this page. Group pages exclude the
   * group header itself (the page renders its title/body); nested
   * groups and leaves keep their document order.
   */
  nodes: LearnerQuizQuestionNode[];
}

export function buildQuizSections(
  questions: LearnerQuizQuestionNode[],
): QuizSection[] {
  const sections: QuizSection[] = [];
  let run: LearnerQuizQuestionNode[] = [];
  const flushRun = () => {
    if (run.length === 0) return;
    sections.push({
      key: `ungrouped-${sections.length}`,
      group: null,
      title: "Ungrouped questions",
      label: "Ungrouped questions",
      nodes: run,
    });
    run = [];
  };
  for (let i = 0; i < questions.length; i += 1) {
    const node = questions[i];
    if (node.kind === "group" && node.parent_id === null) {
      flushRun();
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
      });
      i = j - 1;
    } else {
      run.push(node);
    }
  }
  flushRun();
  // Name each ungrouped run after its neighboring groups so repeated
  // "Ungrouped questions" chips stay distinguishable in the nav.
  for (let i = 0; i < sections.length; i += 1) {
    const section = sections[i];
    if (section.group !== null) continue;
    const prev = sections[i - 1];
    const next = sections[i + 1];
    if (prev?.group && next?.group) {
      section.label = `Between ${prev.title} and ${next.title}`;
    } else if (next?.group) {
      section.label = `Before ${next.title}`;
    } else if (prev?.group) {
      section.label = `After ${prev.title}`;
    }
  }
  return sections;
}
