import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import {
  getAssignmentRegradeWindow,
  getCourse,
  listAllAssignments,
  updateAssignmentRegradeWindow,
  type Assignment,
  type AssignmentRegradeWindow,
  type CourseDetail,
} from "../api/client";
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
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";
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

function SetupOption({
  title,
  description,
  to,
  linkLabel,
  disabledReason,
}: {
  title: string;
  description: string;
  to: string;
  linkLabel: string;
  disabledReason?: string;
}) {
  return (
    <div className="flex flex-col rounded-lg border border-slate-200 bg-white p-5">
      <h2 className="font-semibold text-slate-900">{title}</h2>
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
  usePageTitle(variant === "settings" ? "Assignment settings" : "Set up assignment");
  const { courseId, assignmentId } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const [course, setCourse] = useState<CourseDetail | null>(null);
  const [assignment, setAssignment] = useState<Assignment | null>(null);
  const [windowDoc, setWindowDoc] = useState<AssignmentRegradeWindow | null>(null);
  const [windowMode, setWindowMode] = useState<RegradeWindowMode>("inherit");
  const [windowDays, setWindowDays] = useState("");
  const [windowSaving, setWindowSaving] = useState(false);
  const {
    fieldErrors: windowFieldErrors,
    formError: windowFormError,
    setLocalFieldError: setWindowFieldError,
    clearFieldError: clearWindowFieldError,
    clearErrors: clearWindowErrors,
    applyApiError: applyWindowApiError,
  } = useFormErrors("Could not save regrade window.");
  const [windowSaved, setWindowSaved] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);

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
      if (found) {
        const doc = await getAssignmentRegradeWindow(courseId, Number(found.id));
        setWindowDoc(doc);
        setWindowMode(windowModeFromAssessment(doc.regrade_request_window_days, doc.regrade_request_window_unlimited));
        setWindowDays(doc.regrade_request_window_days === null ? "" : String(doc.regrade_request_window_days));
      } else {
        setWindowDoc(null);
      }
      clearWindowErrors();
      setWindowSaved(false);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load assignment.");
    } finally {
      setLoaded(true);
    }
  }, [courseId, assignmentId, clearWindowErrors]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function saveWindow() {
    if (!courseId || !assignment || windowSaving) return;
    clearWindowErrors();
    setWindowSaved(false);
    const payload = assessmentWindowPayload(windowMode, windowDays);
    if (payload === null) {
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
        payload,
      );
      setWindowDoc(updated);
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
      applyWindowApiError(e, ASSIGNMENT_WINDOW_FIELD_TARGETS, "Could not save regrade window.");
    } finally {
      setWindowSaving(false);
    }
  }

  if (error) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!loaded || !course) {
    return <LoadingState label="Loading assignment…" />;
  }
  if (!assignment) {
    return (
      <EmptyState
        title="Assignment not found"
        description="This LMS assignment is not synced to the course, or it has already been removed."
      />
    );
  }

  const isInstructor = course.role === "instructor";
  const isStaff = isInstructor || course.role === "ta";
  const alreadyMapped =
    isExamMapped(assignment) ||
    assignment.has_pdf_assignment ||
    assignment.has_code_project ||
    assignment.has_quiz;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">
          {variant === "settings" ? "Settings" : `Set up ${assignment.name}`}
          <span className="ml-2 text-sm font-normal text-slate-600">
            {formatPoints(assignment.points_possible)}
          </span>
        </h1>
        <p className="mt-1 text-sm text-slate-600">
          {variant === "settings"
            ? "Configure assignment-level settings that apply across the exam workflow."
            : assignment.lms_linked === false
              ? "This CornMark assignment is not linked to the LMS yet — grade export and submission import stay disabled until it is linked via LTI."
              : "Choose how students submit work for this LMS assignment. CornMark links to the existing LMS assignment; it never creates one."}
        </p>
        {variant === "setup" && alreadyMapped ? (
          <p role="status" className="mt-2 text-sm text-amber-700">
            This assignment already has CornMark grading set up — pick an option
            below only to review or change it.
          </p>
        ) : null}
      </div>

      {(isInstructor || variant === "settings") && windowDoc ? (
        <section className="rounded-lg border border-slate-200 bg-white p-4">
          <h2 className="text-lg font-semibold">Regrade request window</h2>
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
          {!isInstructor ? (
            <p className="mt-3 text-sm text-slate-600">
              Only course instructors can change the regrade request window.
            </p>
          ) : null}
          {isInstructor ? (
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
                  Regrade window saved.
                </p>
              ) : null}
              <div className="sm:col-span-2">
                <button
                  type="submit"
                  disabled={windowSaving}
                  className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
                >
                  {windowSaving ? "Saving…" : "Save regrade window"}
                </button>
              </div>
            </form>
          ) : null}
        </section>
      ) : null}

      {variant === "setup" ? (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
          <SetupOption
            title="Exam"
            description="For in-person paper exams. Upload a blank template, split scanned packets, verify student matches, grade against a rubric matrix, and export scores."
            to={`/courses/${courseId}/assignments/${assignmentId}/exam-template`}
            linkLabel="Set up exam"
            disabledReason={
              isInstructor
                ? undefined
                : "Exam setup is instructor-only."
            }
          />
          <SetupOption
            title="PDF assignment"
            description="Students upload a single PDF per attempt (worksheets, problem sets). Optional group submissions; instructors grade each submission against an outline and rubric."
            to={`/courses/${courseId}/pdf-assignments?new=1&assignment=${assignmentId}`}
            linkLabel="Set up assignment"
            disabledReason={
              isStaff ? undefined : "Assignment setup requires staff access."
            }
          />
          <SetupOption
            title="Quiz"
            description="Auto-graded quizzes with manual grading fallback, attempts, and LMS grade export once linked."
            to={`/courses/${courseId}/quizzes?new=1&assignment=${assignmentId}`}
            linkLabel="Set up quiz"
            disabledReason={
              isStaff ? undefined : "Quiz setup requires staff access."
            }
          />
          <SetupOption
            title="Code project"
            description="Students write and submit code in a chosen language. Automated tests plus manual rubric criteria, with attempt limits and cooldowns."
            to={`/courses/${courseId}/code-projects?new=1&assignment=${assignmentId}`}
            linkLabel="Set up project"
            disabledReason={
              isStaff ? undefined : "Project setup requires staff access."
            }
          />
        </div>
      ) : null}
    </div>
  );
}
