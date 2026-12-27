import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router";

import {
  getAssignment,
  getCodeProject,
  getCourse,
  getPdfAssignment,
  getPdfAssignmentByAssignmentId,
  getQuiz,
  listAllAssignments,
  listCodeProjects,
  listPdfAssignments,
  listQuizzes,
  type Assignment,
} from "../api/client";
import { onCourseRenamed } from "../lib/courseUpdates";
import { submissionCollectionDone } from "../lib/workflowStates";
import { HelpLink } from "./HelpLink";
import { CurrentGlyph, DoneGlyph, LockGlyph } from "./StepStateIcons";

export type CourseTab =
  | "overview"
  | "exams"
  | "assignments"
  | "quizzes"
  | "code-projects"
  | "extensions"
  | "roster"
  | "settings";

const TABS: { key: CourseTab; label: string; path: (courseId: string) => string }[] = [
  { key: "overview", label: "Overview", path: (id) => `/courses/${id}` },
  { key: "roster", label: "Roster", path: (id) => `/courses/${id}/roster` },
  { key: "exams", label: "Exams", path: (id) => `/courses/${id}/exams` },
  {
    key: "assignments",
    label: "Assignments",
    path: (id) => `/courses/${id}/assignments`,
  },
  {
    key: "quizzes",
    label: "Quizzes",
    path: (id) => `/courses/${id}/quizzes`,
  },
  {
    key: "code-projects",
    label: "Code projects",
    path: (id) => `/courses/${id}/code-projects`,
  },
  { key: "extensions", label: "Extensions", path: (id) => `/courses/${id}/extensions` },
  { key: "settings", label: "Settings", path: (id) => `/courses/${id}/settings` },
];

// Staff course pages live under /courses/:courseId/…; learner pages use
// /learner/courses/… and get no course navigation here.
const COURSE_PATH = /^\/courses\/([^/]+)(?:\/(.*))?$/;

type CourseContext = {
  courseId: string;
  rest: string;
  segments: string[];
};

function courseContext(pathname: string): CourseContext | null {
  const match = COURSE_PATH.exec(pathname);
  if (!match) return null;
  const rest = match[2] ?? "";
  return {
    courseId: match[1],
    rest,
    segments: rest ? rest.split("/") : [],
  };
}

// Exam-only workflow pages now live under /exams/:assignmentId/. The
// legacy /assignments/:assignmentId/ spelling redirects for these sub-pages.
// grading-matrix/review/grading/:versionId intentionally remain assignment
// paths because exams and PDF assignments share that grading pipeline.
const EXAM_ONLY_SUBS = new Set([
  "settings",
  "exam-template",
  "scan-batches",
  "verify-matches",
  "answer-groups",
]);
const PDF_OWNED_SUBS = new Set(["outline", "template", "submissions"]);
const SHARED_SUBS = new Set(["grading-matrix", "review", "grading"]);

function isExamMapped(a: Assignment): boolean {
  return (
    a.has_template ||
    a.has_batches ||
    a.has_confirmed_matches ||
    a.has_outline ||
    a.has_grades
  );
}

type SectionKind = "pdf" | "quiz" | "project" | "exam";

/** Assignment workflow-progression flags backing step done/locked state. */
type WorkflowFlags = {
  has_template: boolean;
  has_batches: boolean;
  has_confirmed_matches: boolean;
  has_outline: boolean;
  has_grades: boolean;
  has_submissions: boolean;
};

function workflowFlags(a: {
  has_template: boolean;
  has_batches: boolean;
  has_confirmed_matches: boolean;
  has_outline: boolean;
  has_grades: boolean;
  has_submissions: boolean;
}): WorkflowFlags {
  return {
    has_template: a.has_template,
    has_batches: a.has_batches,
    has_confirmed_matches: a.has_confirmed_matches,
    has_outline: a.has_outline,
    has_grades: a.has_grades,
    has_submissions: a.has_submissions,
  };
}

type ResolvedSection = {
  kind: SectionKind;
  /** Entity id used in the section's own path prefix. */
  entityId: string;
  /** LMS assignment id for shared /assignments/:aid/ links (pdf sections). */
  assignmentId?: string;
  /** Display name of the entity (e.g. "Exam 1", "Test quiz"). */
  entityName?: string;
  /** PDF submission format; fixed-length assignments have a template step. */
  submissionFormat?: "variable" | "fixed";
  /** Quiz/project publication state; downstream steps gate on "published". */
  entityState?: string;
  /** Workflow progression flags, when the section kind gates steps. */
  flags?: WorkflowFlags;
};

const SECTION_COURSE_TAB: Record<SectionKind, CourseTab> = {
  pdf: "assignments",
  quiz: "quizzes",
  project: "code-projects",
  exam: "exams",
};

const SECTION_HELP_SLUG: Record<SectionKind, string> = {
  pdf: "pdf-assignments-staff",
  quiz: "quizzes-staff",
  project: "code-projects-staff",
  exam: "exam-grading-workflow",
};

type SectionTab = {
  label: string;
  to: string;
  active: boolean;
  /**
   * Workflow state for progression-gated steps: "done" shows a filled
   * check, "current" a blue right-arrow circle, and "locked" renders the
   * tab as a disabled non-link with a lock glyph. Undefined steps render plain.
   */
  state?: "done" | "current" | "locked";
  /** How to unlock a locked step, used for its screen-reader reason. */
  hint?: string;
};

/**
 * Assign workflow states to ordered progression-gated steps. Tracked
 * available-but-incomplete steps are current, completed tracked steps are
 * done, unavailable steps are locked, and steps without an applicable
 * completion signal render plain. Independent setup steps can legitimately
 * be current in parallel; non-monotonic data still renders each step
 * independently.
 */
function chainStates(
  steps: { label: string; done?: boolean; available: boolean }[],
): Map<string, "done" | "current" | "locked"> {
  const states = new Map<string, "done" | "current" | "locked">();
  for (const step of steps) {
    if (!step.available) {
      states.set(step.label, "locked");
    } else if (step.done === true) {
      states.set(step.label, "done");
    } else if (step.done === false) {
      // Every tracked available-but-incomplete step is current: independent
      // setup steps (exam outline/template) can be worked in parallel, and
      // in a strictly chained pipeline everything past the first incomplete
      // step is locked anyway, so this collapses to a single current step
      // there. Steps with no applicable completion signal render plain.
      states.set(step.label, "current");
    }
  }
  return states;
}

function pathMatches(pathname: string, to: string, exact = false): boolean {
  return exact
    ? pathname === to
    : pathname === to || pathname.startsWith(`${to}/`);
}

function sectionTabs(
  kind: SectionKind,
  courseId: string,
  section: ResolvedSection,
  pathname: string,
  includeExamTemplate = true,
): { label: string; tabs: SectionTab[] } {
  const aid = section.assignmentId;
  const shared = (sub: string) =>
    aid ? `/courses/${courseId}/assignments/${aid}/${sub}` : null;

  switch (kind) {
    case "pdf": {
      const base = `/courses/${courseId}/assignments/${section.entityId}`;
      const tabs: SectionTab[] = [
        { label: "Settings", to: base, active: pathMatches(pathname, base, true) },
        {
          label: "Outline",
          to: `${base}/outline`,
          active: pathMatches(pathname, `${base}/outline`),
        },
        ...(section.submissionFormat === "fixed"
          ? [
              {
                label: "Template",
                to: `${base}/template`,
                active: pathMatches(pathname, `${base}/template`),
              },
            ]
          : []),
        {
          label: "Submissions",
          to: `${base}/submissions`,
          active: pathMatches(pathname, `${base}/submissions`),
        },
      ];
      const gradingTo = shared("grading-matrix");
      const reviewTo = shared("review");
      if (gradingTo) {
        tabs.push({
          label: "Grading",
          to: gradingTo,
          active:
            pathMatches(pathname, gradingTo) ||
            pathMatches(pathname, `/courses/${courseId}/assignments/${aid}/grading`),
        });
      }
      if (reviewTo) {
        tabs.push({
          label: "Review & export",
          to: reviewTo,
          active: pathMatches(pathname, reviewTo),
        });
      }
      // Grading needs the outline; review needs grades. Submission collection
      // becomes the current phase once outline setup is complete and is done
      // once learner work exists; before then it is a parallel plain workspace.
      // The fixed-length Template has no completion signal, so it stays plain.
      if (section.flags) {
        const states = chainStates([
          { label: "Outline", done: section.flags.has_outline, available: true },
          {
            label: "Submissions",
            done: submissionCollectionDone(
              section.flags.has_submissions,
              section.flags.has_outline,
            ),
            available: true,
          },
          {
            label: "Grading",
            done: section.flags.has_grades,
            available: section.flags.has_outline && section.flags.has_submissions,
          },
          { label: "Review & export", done: false, available: section.flags.has_grades },
        ]);
        const hints: Record<string, string> = {
          Grading: section.flags.has_outline
            ? "Receive a submission"
            : "Set up the outline",
          "Review & export": "Save at least one grade",
        };
        for (const tab of tabs) {
          const state = states.get(tab.label);
          if (state) {
            tab.state = state;
            if (state === "locked") tab.hint = hints[tab.label];
          }
        }
      }
      return { label: "Assignment sections", tabs };
    }
    case "quiz": {
      const base = `/courses/${courseId}/quizzes/${section.entityId}`;
      const tabs: SectionTab[] = [
        { label: "Settings", to: base, active: pathMatches(pathname, base, true) },
        {
          label: "Outline",
          to: `${base}/outline`,
          // Preview is reached from the outline page, so it highlights it.
          active:
            pathMatches(pathname, `${base}/outline`) ||
            pathMatches(pathname, `${base}/rubric`) ||
            pathMatches(pathname, `${base}/preview`),
        },
        {
          label: "Submissions",
          to: `${base}/submissions`,
          active: pathMatches(pathname, `${base}/submissions`),
        },
        { label: "Grading", to: `${base}/grading`, active: pathMatches(pathname, `${base}/grading`) },
        { label: "Review & export", to: `${base}/review`, active: pathMatches(pathname, `${base}/review`) },
      ];
      // Publication is the quiz's setup-completion signal: submissions
      // cannot exist before it, grading needs submitted attempts, and
      // review needs grades. Settings is a parallel workspace with no
      // completion signal, so it carries no state icon.
      if (section.flags) {
        const f = section.flags;
        const published = section.entityState === "published";
        const states = chainStates([
          { label: "Outline", done: published, available: true },
          {
            label: "Submissions",
            done: submissionCollectionDone(f.has_submissions, published),
            available: published || f.has_submissions,
          },
          { label: "Grading", done: f.has_grades, available: f.has_submissions },
          { label: "Review & export", done: false, available: f.has_grades },
        ]);
        const hints: Record<string, string> = {
          Submissions: "Publish the quiz",
          Grading: published ? "Receive a submission" : "Publish the quiz",
          "Review & export": "Save at least one grade",
        };
        for (const tab of tabs) {
          const state = states.get(tab.label);
          if (state) {
            tab.state = state;
            if (state === "locked") tab.hint = hints[tab.label];
          }
        }
      }
      return { label: "Quiz sections", tabs };
    }
    case "project": {
      const base = `/courses/${courseId}/code-projects/${section.entityId}`;
      const tabs: SectionTab[] = [
        { label: "Settings", to: base, active: pathMatches(pathname, base, true) },
        {
          label: "Tests",
          to: `${base}/tests`,
          active: pathMatches(pathname, `${base}/tests`),
        },
        {
          label: "Submissions",
          to: `${base}/submissions`,
          active:
            pathMatches(pathname, `${base}/submissions`) &&
            // Grading/review tabs own the grading and review workspaces.
            !pathMatches(pathname, `${base}/grading`) &&
            !pathMatches(pathname, `${base}/review`),
        },
        {
          label: "Grading",
          to: `${base}/grading`,
          active: pathMatches(pathname, `${base}/grading`),
        },
        {
          label: "Review & export",
          to: `${base}/review`,
          active: pathMatches(pathname, `${base}/review`),
        },
      ];
      // Same chain shape as quizzes: tests are the setup workspace,
      // publication completes setup, and grading/review gate on the
      // assignment-level submission and grade signals.
      if (section.flags) {
        const f = section.flags;
        const published = section.entityState === "published";
        const states = chainStates([
          { label: "Tests", done: published, available: true },
          {
            label: "Submissions",
            done: submissionCollectionDone(f.has_submissions, published),
            available: published || f.has_submissions,
          },
          { label: "Grading", done: f.has_grades, available: f.has_submissions },
          { label: "Review & export", done: false, available: f.has_grades },
        ]);
        const hints: Record<string, string> = {
          Submissions: "Publish the project",
          Grading: published ? "Receive a submission" : "Publish the project",
          "Review & export": "Save at least one grade",
        };
        for (const tab of tabs) {
          const state = states.get(tab.label);
          if (state) {
            tab.state = state;
            if (state === "locked") tab.hint = hints[tab.label];
          }
        }
      }
      return { label: "Code project sections", tabs };
    }
    case "exam": {
      const base = `/courses/${courseId}/exams/${section.entityId}`;
      const sharedBase = `/courses/${courseId}/assignments/${section.entityId}`;
      const defs: [string, string, boolean][] = [
        ["Settings", "settings", false],
        ["Outline", "outline", false],
        ["Exam template", "exam-template", false],
        ["Scan batches", "scan-batches", false],
        ["Verify matches", "verify-matches", false],
        ["Grading", "grading-matrix", true],
        ["Review & export", "review", true],
      ];
      const visibleDefs = includeExamTemplate
        ? defs
        : defs.filter(([label]) => label !== "Exam template");
      const tabs: SectionTab[] = visibleDefs.map(([label, sub, isShared]) => {
        const to = `${isShared ? sharedBase : base}/${sub}`;
        const active =
          pathMatches(pathname, to) ||
          // The grading workspace and answer groups belong to grading.
          (sub === "grading-matrix" &&
            (pathMatches(pathname, `${sharedBase}/grading`) ||
              pathMatches(pathname, `${base}/answer-groups`))) ||
          // Keep the assignment setup chooser grouped under Settings for mapped exams.
          (sub === "settings" && pathMatches(pathname, `${sharedBase}/setup`));
        return { label, to, active };
      });
      // The scan pipeline gates progression exactly like the exams overview
      // stepper: each step unlocks once its prerequisite output exists.
      if (section.flags) {
        const f = section.flags;
        const states = chainStates([
          { label: "Outline", done: f.has_outline, available: true },
          { label: "Exam template", done: f.has_template, available: true },
          { label: "Scan batches", done: f.has_batches, available: f.has_template },
          { label: "Verify matches", done: f.has_confirmed_matches, available: f.has_batches },
          { label: "Grading", done: f.has_grades, available: f.has_confirmed_matches },
          { label: "Review & export", done: false, available: f.has_grades },
        ]);
        const hints: Record<string, string> = {
          "Scan batches": "Upload an exam template",
          "Verify matches": "Upload and split a scan batch",
          Grading: "Confirm at least one packet match",
          "Review & export": "Save at least one grade",
        };
        for (const tab of tabs) {
          const state = states.get(tab.label);
          if (state) {
            tab.state = state;
            if (state === "locked") tab.hint = hints[tab.label];
          }
        }
      }
      return { label: "Exam sections", tabs };
    }
  }
}

function courseTabFor(
  context: CourseContext | null,
  section: ResolvedSection | null,
): CourseTab {
  if (!context) return "overview";
  const [head, second] = context.segments;
  if (!head) return "overview";
  if (head === "roster") return "roster";
  if (head === "exams") return "exams";
  if (head === "pdf-assignments") return "assignments";
  if (head === "quizzes") return "quizzes";
  if (head === "code-projects") return "code-projects";
  if (head === "extensions") return "extensions";
  if (head === "settings") return "settings";
  if (head === "assignments") {
    if (!second) return "assignments";
    const sub = context.segments[2];
    // Canonical PDF-assignment detail/workflow pages use the Assignments tab.
    if (!sub || PDF_OWNED_SUBS.has(sub)) return "assignments";
    // Legacy exam-only spelling redirects, but keep the stable tab active.
    if (EXAM_ONLY_SUBS.has(sub)) return "exams";
    if (section) return SECTION_COURSE_TAB[section.kind];
    // The setup chooser belongs to course overview until the assignment's
    // mapping resolves (unmapped assignments have no entity section).
    if (sub === "setup") return "overview";
    if (SHARED_SUBS.has(sub)) return "exams";
  }
  return "overview";
}

function helpSlugFor(
  section: ResolvedSection | null,
  tab: CourseTab,
): string | undefined {
  if (section) return SECTION_HELP_SLUG[section.kind];
  switch (tab) {
    case "overview":
    case "roster":
      return "courses-and-roles";
    case "exams":
      return "exam-grading-workflow";
    case "assignments":
      return "pdf-assignments-staff";
    case "quizzes":
      return "quizzes-staff";
    case "code-projects":
    case "extensions":
      return "code-projects-staff";
    default:
      return undefined;
  }
}

function sectionKeyFor(context: CourseContext): string {
  const [head, entity, sub] = context.segments;
  if (!head) return "";
  let resolutionClass = "entity";
  if (head === "exams" && entity) {
    resolutionClass = "exam";
  } else if ((head === "assignments" || head === "pdf-assignments") && entity) {
    if (!sub || PDF_OWNED_SUBS.has(sub)) resolutionClass = "pdf";
    else if (sub === "setup") resolutionClass = "setup";
    else if (SHARED_SUBS.has(sub ?? "")) resolutionClass = "shared";
    else if (EXAM_ONLY_SUBS.has(sub ?? "")) resolutionClass = "legacy-exam";
    else resolutionClass = "other";
  }
  return `${context.courseId}:${head}/${entity ?? ""}:${resolutionClass}`;
}

/**
 * Resolve which entity section (if any) the current path belongs to.
 * Returns null for course-level pages and the unmapped-assignment setup
 * chooser. Async lookups are needed where the path alone does not identify
 * the entity (PDF assignments store their LMS assignment id server-side).
 */
async function resolveSection(
  courseId: string,
  segments: string[],
): Promise<ResolvedSection | null> {
  const [head, entity, sub] = segments;

  const isPdfOwnedPath =
    head === "pdf-assignments" ||
    (head === "assignments" && (!sub || PDF_OWNED_SUBS.has(sub ?? "")));
  if (isPdfOwnedPath && entity) {
    const routeId = Number(entity);
    if (Number.isNaN(routeId)) return null;
    // Legacy /pdf-assignments/:id paths carry the profile id; canonical
    // /assignments/:id paths carry the underlying assignment id.
    const pdf =
      head === "pdf-assignments"
        ? await getPdfAssignment(courseId, routeId)
        : await getPdfAssignmentByAssignmentId(courseId, routeId);
    // Workflow flags gate the grading/review tabs; resolution must still
    // succeed (without state icons) when the assignment list fails.
    const assignments = await listAllAssignments(courseId).catch(() => []);
    const assignment = assignments.find(
      (a) => String(a.id) === String(pdf.assignment_id),
    );
    return {
      kind: "pdf",
      entityId: String(pdf.assignment_id),
      assignmentId: String(pdf.assignment_id),
      entityName: pdf.assignment_name,
      submissionFormat: pdf.submission_format,
      flags: assignment ? workflowFlags(assignment) : undefined,
    };
  }

  if (head === "exams" && entity) {
    const assignments = await listAllAssignments(courseId).catch(() => []);
    const assignment = assignments.find(
      (a) => a.id === entity || String(a.id) === entity,
    );
    if (!assignment) return null;
    if (
      assignment.has_pdf_assignment ||
      assignment.has_quiz ||
      assignment.has_code_project
    ) {
      return null;
    }
    return {
      kind: "exam",
      entityId: entity,
      entityName: assignment.name,
      flags: workflowFlags(assignment),
    };
  }

  if (head === "quizzes" && entity) {
    const quizId = Number(entity);
    if (Number.isNaN(quizId)) return null;
    const quiz = await getQuiz(courseId, quizId).catch(() => null);
    // Workflow flags gate the grading/review tabs; resolution must still
    // succeed (without state icons) when the assignment list fails.
    const assignments = await listAllAssignments(courseId).catch(() => []);
    const assignment = quiz
      ? assignments.find((a) => String(a.id) === String(quiz.assignment_id))
      : undefined;
    return {
      kind: "quiz",
      entityId: String(quizId),
      assignmentId: quiz ? String(quiz.assignment_id) : undefined,
      entityName: quiz?.assignment_name,
      entityState: quiz?.state,
      flags: assignment ? workflowFlags(assignment) : undefined,
    };
  }

  if (head === "code-projects" && entity) {
    const projectId = Number(entity);
    if (Number.isNaN(projectId)) return null;
    const project = await getCodeProject(courseId, projectId).catch(() => null);
    const assignments = await listAllAssignments(courseId).catch(() => []);
    const assignment = project
      ? assignments.find((a) => String(a.id) === String(project.assignment_id))
      : undefined;
    return {
      kind: "project",
      entityId: String(projectId),
      assignmentId: project ? String(project.assignment_id) : undefined,
      entityName: project?.assignment_name,
      entityState: project?.state,
      flags: assignment ? workflowFlags(assignment) : undefined,
    };
  }

  if (head === "assignments" && entity) {
    const examOnly = EXAM_ONLY_SUBS.has(sub ?? "");
    const shared = SHARED_SUBS.has(sub ?? "") || sub === "setup";
    if (!examOnly && !shared) return null;

    const assignments = await listAllAssignments(courseId);
    const assignment = assignments.find(
      (a) => a.id === entity || String(a.id) === entity,
    );

    if (!assignment) return null;
    if (examOnly) {
      return {
        kind: "exam",
        entityId: entity,
        entityName: assignment.name,
        flags: workflowFlags(assignment),
      };
    }

    const mapped =
      assignment.has_pdf_assignment ||
      assignment.has_quiz ||
      assignment.has_code_project ||
      isExamMapped(assignment);
    if (!mapped) return null;

    if (assignment.has_pdf_assignment) {
      const pdfs = await listPdfAssignments(courseId);
      const pdf = pdfs.find((p) => String(p.assignment_id) === String(assignment.id));
      if (pdf) {
        const detail = await getPdfAssignment(courseId, pdf.id).catch(() => null);
        return {
          kind: "pdf",
          entityId: String(assignment.id),
          assignmentId: String(assignment.id),
          entityName: pdf.assignment_name,
          submissionFormat: detail?.submission_format,
          flags: workflowFlags(assignment),
        };
      }
    }
    if (assignment.has_quiz) {
      const quizzes = await listQuizzes(courseId);
      const quiz = quizzes.find((q) => String(q.assignment_id) === String(assignment.id));
      if (quiz) {
        return {
          kind: "quiz",
          entityId: String(quiz.id),
          assignmentId: String(assignment.id),
          entityName: quiz.assignment_name,
          entityState: quiz.state,
          flags: workflowFlags(assignment),
        };
      }
    }
    if (assignment.has_code_project) {
      const projects = await listCodeProjects(courseId);
      const project = projects.find(
        (p) => String(p.assignment_id) === String(assignment.id),
      );
      if (project) {
        return {
          kind: "project",
          entityId: String(project.id),
          assignmentId: String(assignment.id),
          entityName: project.assignment_name,
          entityState: project.state,
          flags: workflowFlags(assignment),
        };
      }
    }
    if (isExamMapped(assignment) || SHARED_SUBS.has(sub ?? "")) {
      return {
        kind: "exam",
        entityId: entity,
        entityName: assignment.name,
        flags: workflowFlags(assignment),
      };
    }
    return null;
  }

  return null;
}

export function CourseNav() {
  const { pathname } = useLocation();
  const context = courseContext(pathname);
  const courseId = context?.courseId ?? null;

  const [courseInfo, setCourseInfo] = useState<{
    key: string;
    name: string;
    role?: string;
  } | null>(null);
  const [resolved, setResolved] = useState<{
    key: string;
    section: ResolvedSection | null;
  } | null>(null);

  useEffect(() => {
    if (!courseId) return;
    let cancelled = false;
    void getCourse(courseId)
      .then((course) => {
        if (!cancelled) {
          setCourseInfo({
            key: courseId,
            name: course.name ?? "",
            role: course.role ?? undefined,
          });
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [courseId]);

  // CourseNav persists across in-app navigation, so a rename saved on the
  // settings page would otherwise leave a stale name until reload.
  useEffect(() => onCourseRenamed((id, renamed) => {
    if (id === courseId) {
          setCourseInfo((prev) =>
            prev && prev.key === id ? { ...prev, name: renamed } : prev,
          );
        }
  }), [courseId]);

  // Resolution key identifies everything resolveSection() depends on, so
  // navigating between sub-pages of the same entity does not refetch while
  // crossing a resolution-class boundary (e.g. setup → exam-template)
  // does.
  const sectionKey = context ? sectionKeyFor(context) : null;

  // Section identity is cached per key, but workflow flags go stale the
  // moment the user makes progress (template upload, outline publish,
  // match confirmation, first grade). Refresh them from the single
  // assignment resource on every navigation so the nav never lags reality.
  const [liveFlags, setLiveFlags] = useState<{
    key: string;
    flags: WorkflowFlags;
    entityState?: string;
  } | null>(null);

  useEffect(() => {
    if (!context || !sectionKey) return;
    let cancelled = false;
    void resolveSection(context.courseId, context.segments)
      .then((section) => {
        if (!cancelled) setResolved({ key: sectionKey, section });
      })
      .catch(() => {
        if (!cancelled) setResolved({ key: sectionKey, section: null });
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sectionKey]);

  useEffect(() => {
    if (!courseId || !sectionKey) return;
    const section =
      resolved && resolved.key === sectionKey ? resolved.section : null;
    if (!section) return;
    const aid =
      section.kind === "exam" ? section.entityId : section.assignmentId;
    const numericAid = Number(aid);
    if (!aid || Number.isNaN(numericAid)) return;
    let cancelled = false;
    // Quiz/project publication state lives on the entity, not the
    // assignment, and is the unlock signal for their downstream steps —
    // refresh it alongside the flags so publishing takes effect in the
    // nav without a full reload.
    const entityStatePromise: Promise<string | undefined> =
      section.kind === "quiz"
        ? getQuiz(courseId, Number(section.entityId))
            .then((q) => q.state)
            .catch(() => undefined)
        : section.kind === "project"
          ? getCodeProject(courseId, Number(section.entityId))
              .then((proj) => proj.state)
              .catch(() => undefined)
          : Promise.resolve(undefined);
    void Promise.all([getAssignment(courseId, numericAid), entityStatePromise])
      .then(([assignment, entityState]) => {
        if (!cancelled) {
          setLiveFlags({
            key: sectionKey,
            flags: workflowFlags(assignment),
            entityState,
          });
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [pathname, sectionKey, resolved, courseId]);

  if (!context) return null;

  const name = courseInfo?.key === context.courseId ? courseInfo.name : "";
  const section =
    resolved && resolved.key === sectionKey ? resolved.section : null;
  const activeTab = courseTabFor(context, section);
  const helpSlug = helpSlugFor(section, activeTab);
  // Entity workflow pages carry one deep, task-specific HelpLink beside
  // their h1. Keep this overview link on course/list pages only so the
  // header does not show two visually identical "?" affordances.
  const entityWorkflowPage = Boolean(context.segments[1]);
  const includeExamTemplate =
    courseInfo?.key === context.courseId &&
    (courseInfo.role === "instructor" || courseInfo.role === "ta");
  const sectionNav =
    section && context.segments.length > 1
      ? sectionTabs(
          section.kind,
          context.courseId,
          liveFlags && liveFlags.key === sectionKey
            ? {
                ...section,
                flags: liveFlags.flags,
                entityState: liveFlags.entityState ?? section.entityState,
              }
            : section,
          pathname,
          includeExamTemplate,
        )
      : null;
  const lockedHint = sectionNav?.tabs.find(
    (tab) => tab.state === "locked" && tab.hint,
  )?.hint;

  return (
    <div className={activeTab === "settings" ? "mb-2" : "mb-6"}>
      <div className="flex items-center gap-2">
        {/* Course/assessment context lives here; the routed page owns the only h1. */}
        <p className="text-sm font-medium text-slate-600">
          {name || "Course"}
          {section?.entityName ? ` · ${section.entityName}` : ""}
        </p>
        {helpSlug && !entityWorkflowPage ? <HelpLink slug={helpSlug} /> : null}
      </div>
      <nav aria-label="Course sections" className="mt-4 border-b border-slate-200">
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          {TABS.map((tab) => {
            const selected = activeTab === tab.key;
            return (
              <Link
                key={tab.key}
                to={tab.path(context.courseId)}
                aria-current={selected ? "page" : undefined}
                className={`-mb-px border-b-2 px-1 pb-2 text-sm font-medium ${
                  selected
                    ? "border-sky-600 text-sky-700"
                    : "border-transparent text-slate-600 hover:border-slate-300 hover:text-slate-900"
                }`}
              >
                {tab.label}
              </Link>
            );
          })}
        </div>
      </nav>
      {sectionNav ? (
        <nav
          aria-label={sectionNav.label}
          className="mt-2 flex flex-wrap gap-1 border-b border-slate-200 pb-2"
        >
          {sectionNav.tabs.map((tab) => {
            const icon =
              tab.state === "done" ? (
                <DoneGlyph />
              ) : tab.state === "current" ? (
                <CurrentGlyph />
              ) : tab.state === "locked" ? (
                <LockGlyph />
              ) : null;
            // The glyph is decoration; the state is always text for screen
            // readers, so color/shape never carries meaning on its own.
            // The separating space lives outside the visually-hidden span:
            // accessible-name computation trims whitespace at element
            // boundaries, so a leading space inside the span would vanish.
            const srState =
              tab.state === "done" ? (
                <> <span className="sr-only">(completed)</span></>
              ) : tab.state === "current" ? (
                <> <span className="sr-only">(current step)</span></>
              ) : tab.state === "locked" ? (
                <>
                  {" "}
                  <span className="sr-only">
                    {`(locked: ${tab.hint ?? "complete the earlier phases first"})`}
                  </span>
                </>
              ) : null;
            if (tab.state === "locked") {
              return (
                <span
                  key={tab.to}
                  aria-disabled="true"
                  // Direct URLs can still land on a locked page; keep "you
                  // are here" programmatically even though the tab is not a link.
                  aria-current={tab.active ? "page" : undefined}
                  className="cursor-not-allowed rounded px-2.5 py-1 text-sm text-slate-600"
                >
                  {icon}
                  {tab.label}
                  {srState}
                </span>
              );
            }
            return (
              <Link
                key={tab.to}
                to={tab.to}
                aria-current={tab.active ? "page" : undefined}
                className={`rounded px-2.5 py-1 text-sm ${
                  tab.active
                    ? "bg-sky-50 font-medium text-sky-700"
                    : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                }`}
              >
                {icon}
                {tab.label}
                {srState}
              </Link>
            );
          })}
        </nav>
      ) : null}
      {/* Sighted users cannot rely on the lock glyph or screen-reader text:
          the first locked step's remediation is persistent visible content
          (A11Y-25), same as the overview stepper's blocker hint. */}
      {lockedHint ? (
        <p className="mt-1 text-xs text-slate-600">{lockedHint}</p>
      ) : null}
    </div>
  );
}
