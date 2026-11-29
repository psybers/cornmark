import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import {
  ApiError,
  createQuiz,
  getCourse,
  listAllAssignments,
  listQuizSyncPrompts,
  listQuizzes,
  type Assignment,
  type QuizListItem,
  type QuizSyncPrompt,
} from "../api/client";
import { CourseTabs } from "../components/CourseTabs";
import { QuizSyncPromptsPanel } from "../components/QuizSyncPromptsPanel";
import { SubmissionProgress } from "../components/SubmissionProgress";
import { StatusBadge } from "../components/StatusBadge";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { deriveDisplayState, displayStateLabel } from "../lib/displayState";
import { formatDateTimeInTimeZone, formatInTimeZone, parseInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";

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
  const [canvasAssignments, setCanvasAssignments] = useState<Assignment[]>([]);
  const [syncPrompts, setSyncPrompts] = useState<QuizSyncPrompt[]>([]);
  const [courseName, setCourseName] = useState("");
  const [role, setRole] = useState<string | null>(null);
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [searchParams] = useSearchParams();
  const [showCreate, setShowCreate] = useState(
    () => searchParams.get("new") === "1",
  );
  const initialAssignmentId = searchParams.get("assignment") ?? undefined;

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const [course, quizList, a] = await Promise.all([
        getCourse(courseId),
        listQuizzes(courseId),
        listAllAssignments(courseId),
      ]);
      setQuizzes(quizList);
      setCanvasAssignments(a);
      setCourseName(course.name);
      setRole(course.role);
      setLmsTimeZone(course.lms_time_zone ?? null);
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
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!quizzes) {
    return <LoadingState label="Loading quizzes…" />;
  }

  return (
    <div className="space-y-6">
      <CourseTabs courseName={courseName} active="quizzes" />
      <div className="flex items-center justify-between">
        <p className="text-sm text-slate-600">
          Quizzes linked to existing Canvas assignments. Students answer
          online; instructors author questions and publish grades.
        </p>
        {isStaff && !showCreate ? (
          <button
            type="button"
            onClick={() => setShowCreate(true)}
            className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800"
          >
            New quiz
          </button>
        ) : null}
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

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
          assignments={canvasAssignments}
          linkedAssignmentIds={linkedAssignmentIds}
          timeZone={lmsTimeZone}
          initialAssignmentId={initialAssignmentId}
          onCancel={() => setShowCreate(false)}
          onCreated={(quiz) => {
            setShowCreate(false);
            void navigate(`/courses/${courseId}/quizzes/${quiz.id}`);
          }}
        />
      ) : null}

      {quizzes.length === 0 ? (
        <EmptyState
          title="No quizzes yet"
          description={
            isStaff
              ? "Create a quiz to link a Canvas assignment to online quiz grading."
              : "No quizzes have been configured for this course."
          }
        />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Quiz
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Points
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  State
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Open / Due
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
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
                  <td className="px-4 py-3">
                    <Link
                      to={`/courses/${courseId}/quizzes/${q.id}`}
                      className="text-sky-700 hover:underline"
                    >
                      {q.assignment_name}
                    </Link>
                  </td>
                  <td className="px-4 py-3">{q.points_possible}</td>
                  <td className="px-4 py-3">
                    <StatusBadge state={ds}>{displayStateLabel(ds)}</StatusBadge>
                  </td>
                  <td className="px-4 py-3 text-slate-600">
                    {`${open ? formatDateTimeInTimeZone(open, lmsTimeZone) : "—"} / ${due ? formatDateTimeInTimeZone(due, lmsTimeZone) : "—"}`}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3">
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
        </div>
      )}
    </div>
  );
}

interface CreateQuizFormProps {
  courseId: string;
  assignments: Assignment[];
  linkedAssignmentIds: Set<number>;
  timeZone: string | null;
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
  return null;
}

function CreateQuizForm({
  courseId,
  assignments,
  linkedAssignmentIds,
  timeZone,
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
  const [assignmentId, setAssignmentId] = useState(initial?.id ?? "");
  const [openAt, setOpenAt] = useState(() =>
    initial?.unlock_at ? formatInTimeZone(initial.unlock_at, timeZone) : "",
  );
  const [dueAt, setDueAt] = useState(() =>
    initial?.due_at ? formatInTimeZone(initial.due_at, timeZone) : "",
  );
  const [description, setDescription] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const quiz = await createQuiz(courseId, {
        assignment_id: Number(assignmentId),
        open_at: parseInTimeZone(openAt, timeZone),
        due_at: parseInTimeZone(dueAt, timeZone),
        description,
      });
      onCreated(quiz);
    } catch (e) {
      setError(errorDetail(e, "Failed to create quiz."));
      setSubmitting(false);
    }
  }

  return (
    <form
      onSubmit={(e) => void handleSubmit(e)}
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-6"
      aria-label="New quiz"
    >
      <h2 className="text-lg font-semibold">New quiz</h2>
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="quiz-assignment" className="block text-sm font-medium">
            Canvas assignment
          </label>
          <select
            id="quiz-assignment"
            required
            value={assignmentId}
            onChange={(e) => {
              setAssignmentId(e.target.value);
              const selected = assignments.find((a) => a.id === e.target.value);
              // Prefill the quiz window from the Canvas assignment's
              // availability dates, shown in the course timezone like
              // Canvas; leave fields untouched when unset.
              if (selected?.unlock_at) setOpenAt(formatInTimeZone(selected.unlock_at, timeZone));
              if (selected?.due_at) setDueAt(formatInTimeZone(selected.due_at, timeZone));
            }}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            <option value="">Select an assignment…</option>
            {assignments.map((a) => {
              const reason = assignmentUnavailableReason(
                a,
                linkedAssignmentIds.has(Number(a.id)),
              );
              return (
                <option key={a.id} value={a.id} disabled={reason !== null}>
                  {a.name} ({a.points_possible} pts){reason ? ` — ${reason}` : ""}
                </option>
              );
            })}
          </select>
          <p className="mt-1 text-xs text-slate-500">
            Quizzes link to an existing LMS assignment; CornMark never
            creates assignments. Canvas dates are shown in the course timezone.
          </p>
        </div>
        <div>
          <label htmlFor="quiz-open-at" className="block text-sm font-medium">
            Opens at (optional)
          </label>
          <input
            id="quiz-open-at"
            type="datetime-local"
            value={openAt}
            onChange={(e) => setOpenAt(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="quiz-due-at" className="block text-sm font-medium">
            Due at (optional)
          </label>
          <input
            id="quiz-due-at"
            type="datetime-local"
            value={dueAt}
            onChange={(e) => setDueAt(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </div>
        <div className="sm:col-span-2">
          <label htmlFor="quiz-description" className="block text-sm font-medium">
            Description (Markdown, shown to students)
          </label>
          <textarea
            id="quiz-description"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            rows={4}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </div>
      </div>
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={submitting || !assignmentId}
          className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
        >
          {submitting ? "Creating…" : "Create quiz"}
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="rounded border border-slate-300 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          Cancel
        </button>
      </div>
    </form>
  );
}
