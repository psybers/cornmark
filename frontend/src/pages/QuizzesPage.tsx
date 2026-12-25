import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import {
  ApiError,
  createLocalAssignment,
  createQuiz,
  getCourse,
  listAllAssignments,
  listAllCourses,
  listQuizSyncPrompts,
  listQuizzes,
  type Assignment,
  type QuizListItem,
  type QuizSyncPrompt,
  type ExportableAssessment,
} from "../api/client";
import {
  isNewLocalAssignment,
  localAssignmentFieldErrors,
  localAssignmentPayload,
  LocalAssignmentFields,
  NEW_LOCAL_ASSIGNMENT,
} from "../components/LocalAssignmentFields";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
import { InlineRouterLink } from "../components/InlineLink";
import { PageHeader, PageState } from "../components/PageHeader";
import { PhaseLink } from "../components/PhaseLink";
import { QuizSyncPromptsPanel } from "../components/QuizSyncPromptsPanel";
import { SubmissionProgress } from "../components/SubmissionProgress";
import { StatusBadge } from "../components/StatusBadge";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { deriveDisplayState, displayStateLabel } from "../lib/displayState";
import { formatDateTimeInTimeZone, formatInTimeZone, parseInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { ModalDialog } from "../components/ModalDialog";
import { DuplicateQuizDialog } from "../components/DuplicateQuizDialog";
import { CoursePackageExportDialog } from "../components/CoursePackageDialogs";
import { DuplicateAction } from "../components/DuplicateAction";
import { formatPoints } from "../lib/points";
import { type DuplicationCourseRow } from "../lib/duplication";
import { ScrollRegion } from "../components/ScrollRegion";

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .map(([field, msgs]) => `${field}: ${msgs.join(" ")}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return e instanceof Error ? e.message : fallback;
}

export function QuizzesPage() {
  usePageTitle("Quizzes");
  const { courseId } = useParams<{ courseId: string }>();
  const navigate = useNavigate();
  const [quizzes, setQuizzes] = useState<QuizListItem[] | null>(null);
  const [courses, setCourses] = useState<DuplicationCourseRow[] | null>(null);
  const [lmsAssignments, setLmsAssignments] = useState<Assignment[]>([]);
  const [syncPrompts, setSyncPrompts] = useState<QuizSyncPrompt[]>([]);
  const [role, setRole] = useState<string | null>(null);
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);
  const [canCreateLocal, setCanCreateLocal] = useState(false);
  const [hasLms, setHasLms] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [searchParams] = useSearchParams();
  const [showCreate, setShowCreate] = useState(
    () => searchParams.get("new") === "1",
  );
  const [showDuplicate, setShowDuplicate] = useState(false);
  const [exportRef, setExportRef] = useState<ExportableAssessment[] | null>(null);
  const initialAssignmentId = searchParams.get("assignment") ?? undefined;

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const [course, quizList, a, courseRows] = await Promise.all([
        getCourse(courseId),
        listQuizzes(courseId),
        listAllAssignments(courseId),
        listAllCourses(),
      ]);
      setQuizzes(quizList);
      setCourses(courseRows);
      setLmsAssignments(a);
      setRole(course.role);
      setLmsTimeZone(course.lms_time_zone ?? null);
      setCanCreateLocal(
        course.role === "instructor" &&
          (course.lms_provider === "lti" || !course.has_lms),
      );
      setHasLms(course.has_lms);
      setError(null);
      if (course.role === "instructor" || course.role === "ta") {
        try {
          setSyncPrompts(await listQuizSyncPrompts(courseId));
        } catch {
          // Prompt surfacing is best-effort; the list still works without it.
          setSyncPrompts([]);
        }
      }
    } catch (e) {
      setError(errorDetail(e, "Failed to load quizzes."));
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const isStaff = role === "instructor" || role === "ta";
  const linkedAssignmentIds = new Set(quizzes?.map((q) => q.assignment_id) ?? []);

  if (error && !quizzes) {
    return (
      <PageState title="Quizzes">
        <ErrorState detail={error} onRetry={() => void load()} />
      </PageState>
    );
  }
  if (!quizzes) {
    return (
      <PageState title="Quizzes">
        <LoadingState label="Loading quizzes…" />
      </PageState>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Quizzes"
        description="Students answer online; instructors author questions and publish grades."
        actions={
          isStaff ? (
            <>
              <DuplicateAction onClick={() => setShowDuplicate(true)} />
              <Button variant="primary" size="lg"
                onClick={() => setShowCreate(true)}
              >
                New quiz
              </Button>
            </>
          ) : null
        }
      />

      {isStaff && syncPrompts.length > 0 && courseId ? (
        <QuizSyncPromptsPanel
          courseId={courseId}
          timeZone={lmsTimeZone}
          prompts={syncPrompts}
          onResolved={(promptId) => {
            setSyncPrompts((prev) => prev.filter((p) => p.id !== promptId));
            // Accepting a date prompt clears the quiz override — refresh
            // the table's Open/Due columns (mirrors CodeProjectsPage).
            void load();
          }}
        />
      ) : null}

      {showCreate && isStaff && courseId ? (
        <CreateQuizForm
          courseId={courseId}
          assignments={lmsAssignments}
          linkedAssignmentIds={linkedAssignmentIds}
          timeZone={lmsTimeZone}
          canCreateLocal={canCreateLocal}
          hasLms={hasLms}
          initialAssignmentId={initialAssignmentId}
          onCancel={() => setShowCreate(false)}
          onCreated={(quiz) => {
            setShowCreate(false);
            void navigate(`/courses/${courseId}/quizzes/${quiz.id}`);
          }}
        />
      ) : null}

      {exportRef && courseId ? (
        <CoursePackageExportDialog
          courseId={courseId}
          initialRefs={exportRef}
          onClose={() => setExportRef(null)}
        />
      ) : null}

      {showDuplicate && courseId ? (
        <DuplicateQuizDialog
          currentCourseId={courseId}
          courses={courses ?? []}
          onCancel={() => setShowDuplicate(false)}
          onImported={load}
          onDuplicated={(quiz, targetCourseId) => {
            setShowDuplicate(false);
            void navigate(`/courses/${targetCourseId}/quizzes/${quiz.id}`);
          }}
        />
      ) : null}

      {quizzes.length === 0 ? (
        <EmptyState
          title="No quizzes yet"
          description={
            isStaff
              ? "Create a quiz to link an LMS assignment to online quiz grading."
              : "No quizzes have been configured for this course."
          }
        />
      ) : (
        <ScrollRegion label="Quizzes table" className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Quiz
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Points
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Open / Due
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Actions
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Submissions
                </th>
              </tr>
            </thead>
            <tbody>
              {quizzes.map((q) => {
                const open = q.open_at ?? q.effective_open_at;
                const due = q.due_at ?? q.effective_due_at;
                const ds = deriveDisplayState(q.state === "published", open, due);
                return (
                <tr key={q.id} className="border-b border-slate-100 last:border-0">
                  <td className="px-3 py-2">
                    <InlineRouterLink
                      to={`/courses/${courseId}/quizzes/${q.id}`}
                    >
                      {q.assignment_name}
                    </InlineRouterLink>
                    <StatusBadge state={ds} className="ml-2">
                      {displayStateLabel(ds)}
                    </StatusBadge>
                  </td>
                  <td className="px-3 py-2">{formatPoints(q.points_possible)}</td>
                  <td className="px-3 py-2 text-slate-600">
                    {`${open ? formatDateTimeInTimeZone(open, lmsTimeZone) : "—"} / ${due ? formatDateTimeInTimeZone(due, lmsTimeZone) : "—"}`}
                  </td>
                  <td className="px-3 py-2">
                    <span className="flex gap-3">
                      <PhaseLink to={`/courses/${courseId}/quizzes/${q.id}/outline`}>
                        Outline
                      </PhaseLink>
                      {role === "instructor" ? (
                        <Button
                          variant="text"
                          size="sm"
                          onClick={() => setExportRef([{
                            kind: "quiz",
                            id: Number(q.id),
                            assignment_id: Number(q.assignment_id),
                            name: q.assignment_name,
                            points_possible: q.points_possible,
                          }])}
                        >
                          Export
                        </Button>
                      ) : null}
                      <PhaseLink to={`/courses/${courseId}/quizzes/${q.id}/submissions`}>
                        Submissions
                      </PhaseLink>
                      <PhaseLink to={`/courses/${courseId}/quizzes/${q.id}/grading`}>
                        Grading
                      </PhaseLink>
                      <PhaseLink to={`/courses/${courseId}/quizzes/${q.id}/review`}>
                        Review
                      </PhaseLink>
                    </span>
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap">
                    <SubmissionProgress
                      submitted={q.submitted_count}
                      enrolled={q.enrolled_count}
                    />
                  </td>
                </tr>
                );
              })}
            </tbody>
          </table>
        </ScrollRegion>
      )}
    </div>
  );
}

interface CreateQuizFormProps {
  courseId: string;
  assignments: Assignment[];
  linkedAssignmentIds: Set<number>;
  timeZone: string | null;
  canCreateLocal: boolean;
  hasLms: boolean;
  initialAssignmentId?: string;
  onCancel: () => void;
  onCreated: (quiz: { id: number }) => void;
}

function assignmentUnavailableReason(a: Assignment, linked: boolean): string | null {
  if (linked) return "already a quiz";
  if (a.has_quiz) return "already a quiz";
  if (a.has_pdf_assignment) return "already an assignment";
  if (a.has_code_project) return "already a project";
  if (
    a.has_template ||
    a.has_batches ||
    a.has_confirmed_matches ||
    a.has_outline ||
    a.has_grades
  ) {
    return "already an exam";
  }
  // The backend also blocks assignments in a scan/upload ingestion mode
  // even when no content rows are visible yet (ADR 0139 narrowed only
  // the LMS-submissions condition, which never blocked quizzes here).
  if (a.ingestion_mode === "uploaded_scans") return "already an exam";
  if (a.ingestion_mode === "student_uploads") return "already an assignment";
  return null;
}


const CREATE_QUIZ_FIELD_TARGETS = {
  assignment_id: { id: "quiz-assignment", label: "Assignment" },
  name: { id: "quiz-new-assignment-name", label: "Assignment name" },
  points_possible: { id: "quiz-new-assignment-points", label: "Points possible" },
  open_at: { id: "quiz-open-at", label: "Opens at" },
  due_at: { id: "quiz-due-at", label: "Due at" },
  description: { id: "quiz-description", label: "Description" },
} satisfies FieldErrorTargets;

function CreateQuizForm({
  courseId,
  assignments,
  linkedAssignmentIds,
  timeZone,
  canCreateLocal,
  hasLms,
  initialAssignmentId,
  onCancel,
  onCreated,
}: CreateQuizFormProps) {
  const candidate = assignments.find((a) => a.id === initialAssignmentId);
  // Only preselect an assignment whose option would be enabled; a mapped
  // assignment must not submit into a guaranteed backend conflict.
  const initial =
    candidate &&
    !linkedAssignmentIds.has(Number(candidate.id)) &&
    assignmentUnavailableReason(candidate, false) === null
      ? candidate
      : undefined;
  const [assignmentId, setAssignmentId] = useState(
    initial?.id ?? (canCreateLocal && !hasLms ? NEW_LOCAL_ASSIGNMENT : ""),
  );
  const [openAt, setOpenAt] = useState(() =>
    initial?.unlock_at ? formatInTimeZone(initial.unlock_at, timeZone) : "",
  );
  const [dueAt, setDueAt] = useState(() =>
    initial?.due_at ? formatInTimeZone(initial.due_at, timeZone) : "",
  );
  const [description, setDescription] = useState("");
  const [newName, setNewName] = useState("");
  const [newPoints, setNewPoints] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const {
    fieldErrors,
    formError,
    setFieldErrors,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Failed to create quiz.");

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    clearErrors();
    setSubmitting(true);
    try {
      let resolvedAssignmentId = assignmentId;
      if (isNewLocalAssignment(assignmentId)) {
        const localErrors = localAssignmentFieldErrors(newName, newPoints);
        if (Object.keys(localErrors).length > 0) {
          setFieldErrors(localErrors);
          setSubmitting(false);
          return;
        }
        const created = await createLocalAssignment(
          courseId,
          localAssignmentPayload(newName, newPoints),
        );
        resolvedAssignmentId = created.id;
      }
      const quiz = await createQuiz(courseId, {
        assignment_id: Number(resolvedAssignmentId),
        open_at: parseInTimeZone(openAt, timeZone),
        due_at: parseInTimeZone(dueAt, timeZone),
        description,
      });
      onCreated(quiz);
    } catch (e) {
      applyApiError(e, CREATE_QUIZ_FIELD_TARGETS, "Failed to create quiz.");
      setSubmitting(false);
    }
  }

  return (
    <ModalDialog
      ariaLabelledBy="create-quiz-title"
      className="w-full max-w-3xl"
      onClose={onCancel}
    >
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="space-y-4"
      >
        <h2 id="create-quiz-title" className="text-lg font-semibold">New quiz</h2>
        <FieldErrorSummary errors={fieldErrors} targets={CREATE_QUIZ_FIELD_TARGETS} />
        <FormError message={formError} className="text-sm text-red-700" />
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="sm:col-span-2">
            <label htmlFor="quiz-assignment" className="block text-sm font-medium">
              {hasLms ? "LMS assignment" : "Assignment"}
            </label>
            <select
              id="quiz-assignment"
              required
              value={assignmentId}
              onChange={(e) => {
                setAssignmentId(e.target.value);
                clearFieldError("assignment_id");
                const selected = assignments.find((a) => a.id === e.target.value);
                // Prefill the quiz window from the LMS assignment's
                // availability dates, shown in the course timezone like
                // LMS; leave fields untouched when unset.
                if (selected?.unlock_at) setOpenAt(formatInTimeZone(selected.unlock_at, timeZone));
                if (selected?.due_at) setDueAt(formatInTimeZone(selected.due_at, timeZone));
              }}
              {...fieldErrorProps("quiz-assignment", fieldErrors.assignment_id)}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            >
              <option value="">Select an assignment…</option>
              {canCreateLocal ? (
                <option value={NEW_LOCAL_ASSIGNMENT}>
                  + New CornMark assignment…
                </option>
              ) : null}
              {assignments.map((a) => {
                const reason = assignmentUnavailableReason(
                  a,
                  linkedAssignmentIds.has(Number(a.id)),
                );
                return (
                  <option key={a.id} value={a.id} disabled={reason !== null}>
                    {a.name} ({formatPoints(a.points_possible)}){reason ? ` — ${reason}` : ""}
                  </option>
                );
              })}
            </select>
            <FieldErrors id="quiz-assignment" messages={fieldErrors.assignment_id} />
            <p className="mt-1 text-xs text-slate-600">
              {hasLms
                ? canCreateLocal
                  ? "Quizzes link to an existing LMS assignment or a new CornMark assignment. LMS dates are shown in the course timezone."
                  : "Quizzes link to an existing LMS assignment; CornMark never creates assignments. LMS dates are shown in the course timezone."
                : "Quizzes link to a CornMark assignment. Dates are shown in the course timezone."}
            </p>
            {isNewLocalAssignment(assignmentId) ? (
              <div className="mt-3">
                <LocalAssignmentFields
                  idPrefix="quiz-new-assignment"
                  name={newName}
                  points={newPoints}
                  onNameChange={(value) => {
                    setNewName(value);
                    clearFieldError("name");
                  }}
                  onPointsChange={(value) => {
                    setNewPoints(value);
                    clearFieldError("points_possible");
                  }}
                  nameErrors={fieldErrors.name}
                  pointsErrors={fieldErrors.points_possible}
                />
              </div>
            ) : null}
          </div>
          <div>
            <label htmlFor="quiz-open-at" className="block text-sm font-medium">
              Opens at (optional)
            </label>
            <input
              id="quiz-open-at"
              type="datetime-local"
              value={openAt}
              onChange={(e) => {
                setOpenAt(e.target.value);
                clearFieldError("open_at");
              }}
              {...fieldErrorProps("quiz-open-at", fieldErrors.open_at)}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id="quiz-open-at" messages={fieldErrors.open_at} />
          </div>
          <div>
            <label htmlFor="quiz-due-at" className="block text-sm font-medium">
              Due at (optional)
            </label>
            <input
              id="quiz-due-at"
              type="datetime-local"
              value={dueAt}
              onChange={(e) => {
                setDueAt(e.target.value);
                clearFieldError("due_at");
              }}
              {...fieldErrorProps("quiz-due-at", fieldErrors.due_at)}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id="quiz-due-at" messages={fieldErrors.due_at} />
          </div>
          <div className="sm:col-span-2">
            <label htmlFor="quiz-description" className="block text-sm font-medium">
              Description (Markdown, shown to students)
            </label>
            <textarea
              id="quiz-description"
              value={description}
              onChange={(e) => {
                setDescription(e.target.value);
                clearFieldError("description");
              }}
              {...fieldErrorProps("quiz-description", fieldErrors.description)}
              rows={4}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id="quiz-description" messages={fieldErrors.description} />
          </div>
        </div>
        <div className="flex gap-2">
          <Button
            variant="primary"
            size="lg"
            type="submit"
            disabled={submitting || !assignmentId}
          >
            {submitting ? "Creating…" : "Create quiz"}
          </Button>
          <Button
            variant="secondary"
            size="lg"
            type="button"
            onClick={onCancel}
          >
            Cancel
          </Button>
        </div>
      </form>
    </ModalDialog>
  );
}
