import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import {
  ApiError,
  createPdfAssignment,
  getCourse,
  listAllAssignments,
  listPdfAssignments,
  type Assignment,
  type PdfAssignmentListItem,
} from "../api/client";
import { CourseTabs } from "../components/CourseTabs";
import { PhaseLink } from "../components/PhaseLink";
import { StatusBadge } from "../components/StatusBadge";
import { SubmissionProgress } from "../components/SubmissionProgress";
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

export function PdfAssignmentsPage() {
  usePageTitle("Assignments");
  const { courseId } = useParams<{ courseId: string }>();
  const navigate = useNavigate();
  const [assignments, setAssignments] = useState<PdfAssignmentListItem[] | null>(null);
  const [canvasAssignments, setCanvasAssignments] = useState<Assignment[]>([]);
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
      const [course, pdfs, a] = await Promise.all([
        getCourse(courseId),
        listPdfAssignments(courseId),
        listAllAssignments(courseId),
      ]);
      setAssignments(pdfs);
      setCanvasAssignments(a);
      setCourseName(course.name);
      setRole(course.role);
      setLmsTimeZone(course.lms_time_zone ?? null);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load assignments."));
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const isStaff = role === "instructor" || role === "ta";
  const linkedAssignmentIds = new Set(assignments?.map((p) => p.assignment_id) ?? []);
  const assignmentById = new Map(canvasAssignments.map((a) => [Number(a.id), a]));

  if (error && !assignments) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!assignments) {
    return <LoadingState label="Loading assignments…" />;
  }

  return (
    <div className="space-y-6">
      <CourseTabs courseName={courseName} active="assignments" />
      <div className="flex items-center justify-between">
        <p className="text-sm text-slate-600">
          PDF assignments linked to existing Canvas assignments. Students upload a
          single PDF per attempt; instructors set the outline, rubric, and grading.
        </p>
        {isStaff && !showCreate ? (
          <button
            type="button"
            onClick={() => setShowCreate(true)}
            className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800"
          >
            New assignment
          </button>
        ) : null}
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      {showCreate && isStaff && courseId ? (
        <CreatePdfAssignmentForm
          courseId={courseId}
          assignments={canvasAssignments}
          linkedAssignmentIds={linkedAssignmentIds}
          timeZone={lmsTimeZone}
          initialAssignmentId={initialAssignmentId}
          onCancel={() => setShowCreate(false)}
          onCreated={(pdf) => {
            setShowCreate(false);
            void navigate(`/courses/${courseId}/pdf-assignments/${pdf.id}`);
          }}
        />
      ) : null}

      {assignments.length === 0 ? (
        <EmptyState
          title="No PDF assignments yet"
          description={
            isStaff
              ? "Create an assignment to link a Canvas assignment to PDF upload grading."
              : "No PDF assignments have been configured for this course."
          }
        />
      ) : (
        <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Assignment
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
                  Sections
                </th>
                <th scope="col" className="px-4 py-3 font-semibold">
                  Submissions
                </th>
              </tr>
            </thead>
            <tbody>
              {assignments.map((p) => {
                const canvasAssignment = assignmentById.get(p.assignment_id);
                const open = p.open_at ?? p.effective_open_at;
                const due = p.due_at ?? p.effective_due_at;
                const ds = deriveDisplayState(p.published, open, due);
                return (
                  <tr key={p.id} className="border-b border-slate-100 last:border-0">
                    <td className="px-4 py-3">
                      <Link
                        to={`/courses/${courseId}/pdf-assignments/${p.id}`}
                        className="text-sky-700 hover:underline"
                      >
                        {p.assignment_name}
                      </Link>
                    </td>
                    <td className="px-4 py-3">{p.points_possible}</td>
                    <td className="px-4 py-3">
                      <StatusBadge state={ds === "draft" ? "unpublished" : ds}>
                        {ds === "draft" ? "Unpublished" : displayStateLabel(ds)}
                      </StatusBadge>
                    </td>
                    <td className="px-4 py-3 text-slate-600">
                      {`${open ? formatDateTimeInTimeZone(open, lmsTimeZone) : "—"} / ${due ? formatDateTimeInTimeZone(due, lmsTimeZone) : "—"}`}
                    </td>
                    <td className="px-4 py-3">
                      <span className="flex gap-3">
                        <PhaseLink
                          to={`/courses/${courseId}/pdf-assignments/${p.id}/outline`}
                        >
                          Outline
                        </PhaseLink>
                        <PhaseLink
                          to={`/courses/${courseId}/pdf-assignments/${p.id}/submissions`}
                        >
                          Submissions
                        </PhaseLink>
                        <PhaseLink
                          to={`/courses/${courseId}/assignments/${p.assignment_id}/grading-matrix`}
                          enabled={canvasAssignment?.has_outline === true}
                          hint="Set up the outline first"
                        >
                          Grading
                        </PhaseLink>
                        <PhaseLink
                          to={`/courses/${courseId}/assignments/${p.assignment_id}/review`}
                          enabled={canvasAssignment?.has_grades === true}
                          hint="Save at least one grade first"
                        >
                          Review
                        </PhaseLink>
                      </span>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3">
                      <SubmissionProgress
                        submitted={p.submitted_count}
                        enrolled={p.enrolled_count}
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

interface CreatePdfAssignmentFormProps {
  courseId: string;
  assignments: Assignment[];
  linkedAssignmentIds: Set<number>;
  timeZone: string | null;
  initialAssignmentId?: string;
  onCancel: () => void;
  onCreated: (pdf: { id: number }) => void;
}

function CreatePdfAssignmentForm({
  courseId,
  assignments,
  linkedAssignmentIds,
  timeZone,
  initialAssignmentId,
  onCancel,
  onCreated,
}: CreatePdfAssignmentFormProps) {
  const candidate = assignments.find((a) => a.id === initialAssignmentId);
  // Only preselect an assignment whose option would be enabled; a mapped
  // assignment must not submit into a guaranteed backend conflict.
  const initial =
    candidate &&
    !linkedAssignmentIds.has(Number(candidate.id)) &&
    !candidate.has_pdf_assignment &&
    !candidate.has_code_project &&
    !(
      candidate.has_template ||
      candidate.has_batches ||
      candidate.has_confirmed_matches ||
      candidate.has_outline ||
      candidate.has_grades
    )
      ? candidate
      : undefined;
  const [assignmentId, setAssignmentId] = useState(initial?.id ?? "");
  const [openAt, setOpenAt] = useState(() =>
    initial?.unlock_at ? formatInTimeZone(initial.unlock_at, timeZone) : "",
  );
  const [dueAt, setDueAt] = useState(() =>
    initial?.due_at ? formatInTimeZone(initial.due_at, timeZone) : "",
  );
  const [groupSubmissions, setGroupSubmissions] = useState(false);
  const [groupMaxSize, setGroupMaxSize] = useState("");
  const [description, setDescription] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const maxSize = groupMaxSize.trim() === "" ? null : Number(groupMaxSize);
    if (
      groupSubmissions &&
      (maxSize === null || !Number.isFinite(maxSize) || !Number.isInteger(maxSize))
    ) {
      setError("Group max size is required when group submissions are enabled.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const pdf = await createPdfAssignment(courseId, {
        assignment_id: Number(assignmentId),
        open_at: parseInTimeZone(openAt, timeZone),
        due_at: parseInTimeZone(dueAt, timeZone),
        group_submissions: groupSubmissions,
        group_max_size: groupSubmissions ? maxSize : null,
        description,
      });
      onCreated(pdf);
    } catch (e) {
      setError(errorDetail(e, "Failed to create assignment."));
      setSubmitting(false);
    }
  }

  return (
    <form
      onSubmit={(e) => void handleSubmit(e)}
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-6"
      aria-label="New PDF assignment"
    >
      <h2 className="text-lg font-semibold">New PDF assignment</h2>
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="pdf-assignment" className="block text-sm font-medium">
            Canvas assignment
          </label>
          <select
            id="pdf-assignment"
            required
            value={assignmentId}
            onChange={(e) => {
              setAssignmentId(e.target.value);
              const selected = assignments.find((a) => a.id === e.target.value);
              // Prefill the assignment window from the Canvas assignment's
              // availability dates, shown in the course timezone like
              // Canvas; leave fields untouched when unset.
              if (selected?.unlock_at) setOpenAt(formatInTimeZone(selected.unlock_at, timeZone));
              if (selected?.due_at) setDueAt(formatInTimeZone(selected.due_at, timeZone));
            }}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            <option value="">Select an assignment…</option>
            {assignments.map((a) => {
              const linked = linkedAssignmentIds.has(Number(a.id));
              const reason = linked
                ? "already a PDF assignment"
                : a.has_pdf_assignment
                  ? "already a PDF assignment"
                  : a.has_code_project
                    ? "already a project"
                    : a.has_template ||
                        a.has_batches ||
                        a.has_confirmed_matches ||
                        a.has_outline ||
                        a.has_grades
                      ? "already an exam"
                      : null;
              return (
                <option key={a.id} value={a.id} disabled={reason !== null}>
                  {a.name} ({a.points_possible} pts){reason ? ` — ${reason}` : ""}
                </option>
              );
            })}
          </select>
          <p className="mt-1 text-xs text-slate-500">
            PDF assignments link to an existing LMS assignment; CornMark never
            creates assignments. Canvas dates are shown in the course timezone.
          </p>
        </div>
        <div>
          <label htmlFor="pdf-open-at" className="block text-sm font-medium">
            Opens at (optional)
          </label>
          <input
            id="pdf-open-at"
            type="datetime-local"
            value={openAt}
            onChange={(e) => setOpenAt(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="pdf-due-at" className="block text-sm font-medium">
            Due at (optional)
          </label>
          <input
            id="pdf-due-at"
            type="datetime-local"
            value={dueAt}
            onChange={(e) => setDueAt(e.target.value)}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          />
        </div>
        <div className="rounded border border-slate-200 p-3 sm:col-span-2">
          <label className="flex items-center gap-2 text-sm font-medium">
            <input
              type="checkbox"
              checked={groupSubmissions}
              onChange={(e) => setGroupSubmissions(e.target.checked)}
            />
            Group submissions
          </label>
          <p className="mt-1 text-xs text-slate-500">
            Students can form groups of up to the max size; a group submits one
            shared PDF and every member receives the group grade.
          </p>
          {groupSubmissions ? (
            <div className="mt-2">
              <label htmlFor="pdf-group-max" className="block text-sm font-medium">
                Max group size
              </label>
              <input
                id="pdf-group-max"
                type="number"
                min={2}
                step={1}
                value={groupMaxSize}
                onChange={(e) => setGroupMaxSize(e.target.value)}
                className="mt-1 w-32 rounded border border-slate-300 px-2 py-1.5 text-sm"
              />
            </div>
          ) : null}
        </div>
        <div className="sm:col-span-2">
          <label htmlFor="pdf-description" className="block text-sm font-medium">
            Description (Markdown, shown to students)
          </label>
          <textarea
            id="pdf-description"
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
          {submitting ? "Creating…" : "Create assignment"}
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

