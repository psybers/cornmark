import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import {
  ApiError,
  deleteExamTemplate,
  getAssignmentGradingSetupPolicy,
  getAssignmentRegradeWindow,
  getCourse,
  getExamTemplate,
  listAllAssignments,
  listCodeProjects,
  listQuizzes,
  updateAssignmentRegradeWindow,
  type Assignment,
  type AssignmentRegradeWindow,
  type CourseDetail,
  type ExamTemplate,
} from "../api/client";
import { MaxPointsField } from "../components/MaxPointsField";
import { pointsPossibleValidationError } from "../components/LocalAssignmentFields";
import {
  assessmentWindowPayload,
  RegradeWindowFields,
  windowModeFromAssessment,
  type RegradeWindowMode,
} from "../components/RegradeWindowFields";
import {
  FieldErrorSummary,
  FormError,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
import { GradingSetupPolicySection } from "../components/GradingSetupPolicySection";
import { HelpLink } from "../components/HelpLink";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { formatPoints } from "../lib/points";

function isExamMapped(a: Assignment): boolean {
  return (
    a.has_template ||
    a.has_batches ||
    a.has_confirmed_matches ||
    a.has_outline ||
    a.has_grades
  );
}

type WorkflowKind = "exam" | "pdf" | "quiz" | "project";

function mappedWorkflow(a: Assignment): WorkflowKind | null {
  if (a.has_pdf_assignment || a.ingestion_mode === "student_uploads") return "pdf";
  if (a.has_quiz) return "quiz";
  if (a.has_code_project) return "project";
  if (isExamMapped(a) || a.ingestion_mode === "uploaded_scans") return "exam";
  return null;
}

const WORKFLOW_LABELS: Record<WorkflowKind, string> = {
  exam: "Exam",
  pdf: "Assignment",
  quiz: "Quiz",
  project: "Code project",
};

const WORKFLOW_CARD_NOUNS: Record<WorkflowKind, string> = {
  exam: "exam",
  pdf: "assignment",
  quiz: "quiz",
  project: "project",
};

const WORKFLOW_NOUNS: Record<WorkflowKind, string> = {
  exam: "an exam",
  pdf: "an assignment",
  quiz: "a quiz",
  project: "a code project",
};

function incompatibleWorkflowReason(
  option: WorkflowKind,
  current: WorkflowKind | null,
): string | undefined {
  if (!current || current === option) return undefined;
  return `Unavailable — this coursework is already set up as ${WORKFLOW_NOUNS[current]}; one coursework item uses only one CornMark workflow.`;
}

function SetupOption({
  title,
  description,
  to,
  linkLabel,
  disabledReason,
  current = false,
}: {
  title: string;
  description: string;
  to: string;
  linkLabel: string;
  disabledReason?: string;
  current?: boolean;
}) {
  const unavailable = Boolean(disabledReason);
  return (
    <div
      className={`flex flex-col rounded-lg border p-5 ${
        unavailable ? "border-slate-200 bg-slate-50" : "border-slate-200 bg-white"
      }`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="font-semibold text-slate-900">{title}</h2>
        {current ? (
          <span className="rounded bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-800">
            Current workflow
          </span>
        ) : null}
        {unavailable ? (
          <span className="rounded bg-slate-200 px-2 py-0.5 text-xs font-medium text-slate-700">
            Unavailable
          </span>
        ) : null}
      </div>
      <p className="mt-2 flex-1 text-sm text-slate-600">{description}</p>
      <div className="mt-4">
        {disabledReason ? (
          <p className="text-sm text-slate-600">{disabledReason}</p>
        ) : (
          <Link
            to={to}
            className="inline-block rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800"
          >
            {linkLabel}
          </Link>
        )}
      </div>
    </div>
  );
}


const ASSIGNMENT_WINDOW_FIELD_TARGETS = {
  points_possible: { id: "assignment-points-possible", label: "Max points" },
  regrade_request_window_days: {
    id: "assignment-regrade-window-days",
    label: "Days after grade release",
  },
  regrade_request_window_unlimited: {
    id: "assignment-regrade-window-mode",
    label: "Regrade request window",
  },
} satisfies FieldErrorTargets;

export function AssignmentSetupPage({
  variant = "setup",
}: {
  variant?: "setup" | "settings";
}) {
  usePageTitle(variant === "settings" ? "Coursework settings" : "Set up coursework");
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const [course, setCourse] = useState<CourseDetail | null>(null);
  const [assignment, setAssignment] = useState<Assignment | null>(null);
  const [windowDoc, setWindowDoc] = useState<AssignmentRegradeWindow | null>(null);
  const [examTemplate, setExamTemplate] = useState<ExamTemplate | null>(null);
  const [workflowEntities, setWorkflowEntities] = useState<{
    quizId: number | null;
    projectId: number | null;
  }>({ quizId: null, projectId: null });
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [windowMode, setWindowMode] = useState<RegradeWindowMode>("inherit");
  const [windowDays, setWindowDays] = useState("");
  const [maxPoints, setMaxPoints] = useState("");
  const [canEditGradingSetup, setCanEditGradingSetup] = useState(false);
  const [windowSaving, setWindowSaving] = useState(false);
  const {
    fieldErrors: windowFieldErrors,
    formError: windowFormError,
    setLocalFieldError: setWindowFieldError,
    clearFieldError: clearWindowFieldError,
    clearErrors: clearWindowErrors,
    applyApiError: applyWindowApiError,
  } = useFormErrors("Could not save coursework settings.");
  const [windowSaved, setWindowSaved] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const navigate = useNavigate();

  const load = useCallback(async () => {
    if (!courseId || !assignmentId) return;
    try {
      const [courseDetail, all] = await Promise.all([
        getCourse(courseId),
        listAllAssignments(courseId),
      ]);
      const found = all.find((a) => a.id === assignmentId) ?? null;
      setCourse(courseDetail);
      setAssignment(found);
      const staff = courseDetail.role === "instructor" || courseDetail.role === "ta";
      if (found && staff && (found.has_quiz || found.has_code_project)) {
        const [quizzes, projects] = await Promise.all([
          found.has_quiz ? listQuizzes(courseId).catch(() => []) : Promise.resolve([]),
          found.has_code_project ? listCodeProjects(courseId).catch(() => []) : Promise.resolve([]),
        ]);
        const quiz = quizzes.find((q) => String(q.assignment_id) === String(found.id));
        const project = projects.find((p) => String(p.assignment_id) === String(found.id));
        setWorkflowEntities({
          quizId: quiz?.id ?? null,
          projectId: project?.id ?? null,
        });
      } else {
        setWorkflowEntities({ quizId: null, projectId: null });
      }
      if (found) {
        const [doc, gradingPolicy] = await Promise.all([
          getAssignmentRegradeWindow(courseId, Number(found.id)),
          getAssignmentGradingSetupPolicy(courseId, Number(found.id)),
        ]);
        setWindowDoc(doc);
        setCanEditGradingSetup(gradingPolicy.can_edit_grading_setup);
        setMaxPoints(doc.points_possible);
        setWindowMode(windowModeFromAssessment(doc.regrade_request_window_days, doc.regrade_request_window_unlimited));
        setWindowDays(doc.regrade_request_window_days === null ? "" : String(doc.regrade_request_window_days));
        if (variant === "settings") {
          try {
            setExamTemplate(await getExamTemplate(courseId, Number(found.id)));
          } catch (e) {
            if (e instanceof ApiError && e.status === 404) {
              setExamTemplate(null);
            } else {
              throw e;
            }
          }
        } else {
          setExamTemplate(null);
        }
      } else {
        setWindowDoc(null);
        setExamTemplate(null);
      }
      setConfirmingDelete(false);
      setDeleteError(null);
      clearWindowErrors();
      setWindowSaved(false);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load coursework.");
    } finally {
      setLoaded(true);
    }
  }, [courseId, assignmentId, variant, clearWindowErrors]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function saveWindow() {
    if (!courseId || !assignment || windowSaving) return;
    clearWindowErrors();
    setWindowSaved(false);
    const canEditMaxPoints = windowDoc?.lms_linked === false && canEditGradingSetup;
    if (canEditMaxPoints) {
      const pointsError = pointsPossibleValidationError(maxPoints);
      if (pointsError) {
        setWindowFieldError("points_possible", pointsError);
        return;
      }
    }
    const windowPayload = assessmentWindowPayload(windowMode, windowDays);
    if (windowPayload === null) {
      setWindowFieldError(
        "regrade_request_window_days",
        "Enter a whole number of days (0 or more).",
      );
      return;
    }
    setWindowSaving(true);
    try {
      const updated = await updateAssignmentRegradeWindow(
        courseId,
        Number(assignment.id),
        {
          ...windowPayload,
          ...(canEditMaxPoints ? { points_possible: maxPoints.trim() } : {}),
        },
      );
      setWindowDoc(updated);
      setAssignment({ ...assignment, points_possible: updated.points_possible });
      setMaxPoints(updated.points_possible);
      setWindowMode(
        windowModeFromAssessment(
          updated.regrade_request_window_days,
          updated.regrade_request_window_unlimited,
        ),
      );
      setWindowDays(
        updated.regrade_request_window_days === null
          ? ""
          : String(updated.regrade_request_window_days),
      );
      setWindowSaved(true);
    } catch (e) {
      applyWindowApiError(
        e,
        ASSIGNMENT_WINDOW_FIELD_TARGETS,
        "Could not save coursework settings.",
      );
    } finally {
      setWindowSaving(false);
    }
  }

  async function handleDeleteExam() {
    if (!courseId || !assignment || deleteBusy) return;
    setDeleteBusy(true);
    setDeleteError(null);
    try {
      await deleteExamTemplate(courseId, Number(assignment.id));
      navigate(`/courses/${courseId}`);
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : "Failed to delete exam.");
      setDeleteBusy(false);
      setConfirmingDelete(false);
    }
  }

  if (error) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!loaded || !course) {
    return <LoadingState label="Loading coursework…" />;
  }
  if (!assignment) {
    return (
      <EmptyState
        title="Coursework not found"
        description="This coursework is not synced to the course, or it has already been removed."
      />
    );
  }

  const isInstructor = course.role === "instructor";
  const isStaff = isInstructor || course.role === "ta";
  const workflow = mappedWorkflow(assignment);
  const alreadyMapped = workflow !== null;
  const reviewTargets: Record<WorkflowKind, string> = {
    exam: `/courses/${courseId}/exams/${assignmentId}/exam-template`,
    pdf: `/courses/${courseId}/assignments/${assignmentId}`,
    quiz: workflowEntities.quizId
      ? `/courses/${courseId}/quizzes/${workflowEntities.quizId}`
      : `/courses/${courseId}/quizzes`,
    project: workflowEntities.projectId
      ? `/courses/${courseId}/code-projects/${workflowEntities.projectId}`
      : `/courses/${courseId}/code-projects`,
  };

  return (
    <div className="space-y-6">
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-semibold">
            {variant === "settings" ? "Settings" : `Set up ${assignment.name}`}
            <span className="ml-2 text-sm font-normal text-slate-600">
              {formatPoints(assignment.points_possible)}
            </span>
          </h1>
          <HelpLink
            {...(variant === "settings"
              ? STAFF_HELP.examSettings
              : STAFF_HELP.assessmentSetup)}
          />
        </div>
        <p className="mt-1 text-sm text-slate-600">
          {variant === "settings"
            ? "Configure coursework-level settings that apply across the exam workflow."
            : assignment.lms_linked === false
              ? "This coursework is not linked to the LMS yet — grade export and submission import stay disabled until it is linked through LTI."
              : "Choose how students submit work for this coursework. CornMark links to the existing coursework; it never creates coursework in the LMS."}
        </p>
        {variant === "setup" && alreadyMapped && workflow ? (
          <p role="status" className="mt-2 text-sm text-amber-700">
            Current workflow: {WORKFLOW_LABELS[workflow]}. Use the{" "}
            {WORKFLOW_CARD_NOUNS[workflow]} card to review it; the other setup choices
            are unavailable.
          </p>
        ) : null}
      </div>

      {(isStaff || variant === "settings") && windowDoc ? (
        <section className="rounded-lg border border-slate-200 bg-white p-4">
          <h2 className="text-lg font-semibold">Coursework settings</h2>
          <p className="mt-1 text-sm text-slate-600">
            Effective now:{" "}
            {windowDoc.effective_kind === "unlimited"
              ? "unlimited"
              : windowDoc.effective_kind === "disabled"
                ? "disabled"
                : `${windowDoc.effective_days ?? 0} day${windowDoc.effective_days === 1 ? "" : "s"}`}{" "}
            after grade release
            {windowDoc.course_regrade_request_window_unlimited
              ? " (course default: unlimited)"
              : ` (course default: ${windowDoc.course_regrade_request_window_days} day${windowDoc.course_regrade_request_window_days === 1 ? "" : "s"})`}
            .
          </p>
          {isStaff ? (
            <form
              className="mt-3 grid gap-4 sm:grid-cols-2"
              onSubmit={(event) => {
                event.preventDefault();
                void saveWindow();
              }}
            >
              <div className="sm:col-span-2">
                <FieldErrorSummary errors={windowFieldErrors} targets={ASSIGNMENT_WINDOW_FIELD_TARGETS} />
                <FormError message={windowFormError} className="mt-3 text-sm text-red-700" />
              </div>
              <div>
                <MaxPointsField
                  id="assignment-points-possible"
                  value={maxPoints}
                  onChange={(value) => {
                    setMaxPoints(value);
                    setWindowSaved(false);
                    clearWindowFieldError("points_possible");
                  }}
                  lmsLinked={windowDoc.lms_linked}
                  editable={canEditGradingSetup}
                  readOnlyReason="The current grading-setup policy allows only course instructors to change max points."
                  errors={windowFieldErrors.points_possible}
                />
              </div>
              <RegradeWindowFields
                idPrefix="assignment-regrade-window"
                mode={windowMode}
                days={windowDays}
                onModeChange={(mode) => {
                  setWindowMode(mode);
                  setWindowSaved(false);
                  clearWindowFieldError("regrade_request_window_unlimited");
                }}
                onDaysChange={(value) => {
                  setWindowDays(value);
                  setWindowSaved(false);
                  clearWindowFieldError("regrade_request_window_days");
                }}
                modeErrors={windowFieldErrors.regrade_request_window_unlimited}
                daysErrors={windowFieldErrors.regrade_request_window_days}
              />
              {windowSaved ? (
                <p role="status" className="text-sm text-emerald-700 sm:col-span-2">
                  Settings saved.
                </p>
              ) : null}
              <div className="sm:col-span-2">
                <Button
                  variant="primary"
                  size="lg"
                  type="submit"
                  disabled={windowSaving}
                >
                  {windowSaving ? "Saving…" : "Save settings"}
                </Button>
              </div>
            </form>
          ) : null}
        </section>
      ) : null}

      {(isStaff || variant === "settings") ? (
        <GradingSetupPolicySection
          courseId={courseId!}
          assignmentId={Number(assignment.id)}
          isInstructor={isInstructor}
          noun={variant === "settings" ? "exam" : "coursework"}
        />
      ) : null}

      {variant === "setup" ? (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          <SetupOption
            title="Exam"
            description="For in-person paper exams. Upload a blank template, split scanned packets, verify student matches, grade against a rubric matrix, and export scores."
            to={reviewTargets.exam}
            linkLabel={workflow === "exam" ? "Review exam setup" : "Set up exam"}
            disabledReason={
              isStaff
                ? incompatibleWorkflowReason("exam", workflow)
                : "Exam setup requires staff access."
            }
            current={workflow === "exam"}
          />
          <SetupOption
            title="Assignment"
            description="Students upload a single PDF per attempt (worksheets, problem sets). Optional group submissions; instructors grade each submission against an outline and rubric."
            to={
              workflow === "pdf"
                ? reviewTargets.pdf
                : `/courses/${courseId}/assignments?new=1&assignment=${assignmentId}`
            }
            linkLabel={workflow === "pdf" ? "Review assignment" : "Set up assignment"}
            disabledReason={
              isStaff
                ? incompatibleWorkflowReason("pdf", workflow)
                : "Assignment setup requires staff access."
            }
            current={workflow === "pdf"}
          />
          <SetupOption
            title="Quiz"
            description="Auto-graded quizzes with manual grading fallback, attempts, and LMS grade export once linked."
            to={
              workflow === "quiz"
                ? reviewTargets.quiz
                : `/courses/${courseId}/quizzes?new=1&assignment=${assignmentId}`
            }
            linkLabel={workflow === "quiz" ? "Review quiz" : "Set up quiz"}
            disabledReason={
              isStaff
                ? incompatibleWorkflowReason("quiz", workflow)
                : "Quiz setup requires staff access."
            }
            current={workflow === "quiz"}
          />
          <SetupOption
            title="Code project"
            description="Students write and submit code in a chosen language. Automated tests plus manual rubric criteria, with attempt limits and cooldowns."
            to={
              workflow === "project"
                ? reviewTargets.project
                : `/courses/${courseId}/code-projects?new=1&assignment=${assignmentId}`
            }
            linkLabel={workflow === "project" ? "Review project" : "Set up project"}
            disabledReason={
              isStaff
                ? incompatibleWorkflowReason("project", workflow)
                : "Project setup requires staff access."
            }
            current={workflow === "project"}
          />
        </div>
      ) : null}

      {variant === "settings" && isStaff && examTemplate?.can_delete ? (
        <section className="rounded-lg border border-red-200 bg-red-50 p-4">
          <h2 className="text-sm font-semibold text-red-800">Danger zone</h2>
          {deleteError ? (
            <p className="mt-2 text-sm text-red-700">{deleteError}</p>
          ) : null}
          {confirmingDelete ? (
            <div className="mt-2 flex flex-wrap items-center gap-3">
              <span className="text-sm text-red-800">
                Delete this exam? Its blank template and exam versions are removed.
                The exam outline and rubric draft remain.
              </span>
              <Button
                variant="danger"
                size="md"
                type="button"
                disabled={deleteBusy}
                onClick={() => void handleDeleteExam()}
              >
                {deleteBusy ? "Deleting…" : "Confirm delete"}
              </Button>
              <Button variant="subtle" size="sm"
                type="button"
                onClick={() => setConfirmingDelete(false)}
              >
                Keep
              </Button>
            </div>
          ) : (
            <Button
              variant="secondary"
              size="md"
              className="mt-2 border-red-300 text-red-700 hover:bg-red-100"
              onClick={() => setConfirmingDelete(true)}
            >
              Delete exam
            </Button>
          )}
        </section>
      ) : null}
    </div>
  );
}
