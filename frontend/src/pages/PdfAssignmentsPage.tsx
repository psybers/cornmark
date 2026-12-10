import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";

import {
  ApiError,
  createLocalAssignment,
  createPdfAssignment,
  getCourse,
  listAllAssignments,
  listPdfAssignments,
  type Assignment,
  type PdfAssignmentListItem,
} from "../api/client";
import {
  isNewLocalAssignment,
  localAssignmentError,
  localAssignmentPayload,
  LocalAssignmentFields,
  NEW_LOCAL_ASSIGNMENT,
} from "../components/LocalAssignmentFields";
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
  const [lmsAssignments, setLmsAssignments] = useState<Assignment[]>([]);
  const [role, setRole] = useState<string | null>(null);
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);
  const [canCreateLocal, setCanCreateLocal] = useState(false);
  const [hasLms, setHasLms] = useState(true);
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
      setLmsAssignments(a);
      setRole(course.role);
      setLmsTimeZone(course.lms_time_zone ?? null);
      setCanCreateLocal(
        course.role === "instructor" &&
          (course.lms_provider === "lti" || !course.has_lms),
      );
      setHasLms(course.has_lms);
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
  const assignmentById = new Map(lmsAssignments.map((a) => [Number(a.id), a]));

  if (error && !assignments) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!assignments) {
    return <LoadingState label="Loading assignments…" />;
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <p className="text-sm text-slate-600">
          PDF assignments linked to existing LMS assignments. Students upload a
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
          assignments={lmsAssignments}
          linkedAssignmentIds={linkedAssignmentIds}
          timeZone={lmsTimeZone}
          canCreateLocal={canCreateLocal}
          hasLms={hasLms}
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
              ? "Create an assignment to link a LMS assignment to PDF upload grading."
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
                const lmsAssignment = assignmentById.get(p.assignment_id);
                const open = p.open_at ?? p.effective_open_at;
                const due = p.due_at ?? p.effective_due_at;
                const ds = deriveDisplayState(p.state === "published", open, due);
                return (
                  <tr key={p.id} className="border-b border-slate-100 last:border-0">
                    <td className="px-4 py-3">
                      <Link
                        to={`/courses/${courseId}/pdf-assignments/${p.id}`}
                        className="text-sky-700 hover:underline"
                      >
                        {p.assignment_name}
                      </Link>
                      <StatusBadge state={ds} className="ml-2">
                        {displayStateLabel(ds)}
                      </StatusBadge>
                    </td>
                    <td className="px-4 py-3">{p.points_possible}</td>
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
                          enabled={lmsAssignment?.has_outline === true}
                          hint="Set up the outline first"
                        >
                          Grading
                        </PhaseLink>
                        <PhaseLink
                          to={`/courses/${courseId}/assignments/${p.assignment_id}/review`}
                          enabled={lmsAssignment?.has_grades === true}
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
  canCreateLocal: boolean;
  hasLms: boolean;
  initialAssignmentId?: string;
  onCancel: () => void;
  onCreated: (pdf: { id: number }) => void;
}

function CreatePdfAssignmentForm({
  courseId,
  assignments,
  linkedAssignmentIds,
  timeZone,
  canCreateLocal,
  hasLms,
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
    !candidate.has_quiz &&
    !(
      candidate.has_template ||
      candidate.has_batches ||
      candidate.has_confirmed_matches ||
      candidate.has_outline ||
      candidate.has_grades
    )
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
  const [groupSubmissions, setGroupSubmissions] = useState(false);
  const [groupMaxSize, setGroupMaxSize] = useState("");
  const [description, setDescription] = useState("");
  const [submissionFormat, setSubmissionFormat] = useState<"variable" | "fixed">("variable");
  const [newName, setNewName] = useState("");
  const [newPoints, setNewPoints] = useState("");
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
      let resolvedAssignmentId = assignmentId;
      if (isNewLocalAssignment(assignmentId)) {
        const fieldError = localAssignmentError(newName, newPoints);
        if (fieldError) {
          setError(fieldError);
          setSubmitting(false);
          return;
        }
        const created = await createLocalAssignment(
          courseId,
          localAssignmentPayload(newName, newPoints),
        );
        resolvedAssignmentId = created.id;
      }
      const pdf = await createPdfAssignment(courseId, {
        assignment_id: Number(resolvedAssignmentId),
        open_at: parseInTimeZone(openAt, timeZone),
        due_at: parseInTimeZone(dueAt, timeZone),
        group_submissions: groupSubmissions,
        group_max_size: groupSubmissions ? maxSize : null,
        description,
        submission_format: submissionFormat,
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
        <div className="sm:col-span-2">
          <label htmlFor="pdf-assignment" className="block text-sm font-medium">
            {hasLms ? "LMS assignment" : "Assignment"}
          </label>
          <select
            id="pdf-assignment"
            required
            value={assignmentId}
            onChange={(e) => {
              setAssignmentId(e.target.value);
              const selected = assignments.find((a) => a.id === e.target.value);
              // Prefill the assignment window from the LMS assignment's
              // availability dates, shown in the course timezone like
              // LMS; leave fields untouched when unset.
              if (selected?.unlock_at) setOpenAt(formatInTimeZone(selected.unlock_at, timeZone));
              if (selected?.due_at) setDueAt(formatInTimeZone(selected.due_at, timeZone));
            }}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            <option value="">Select an assignment…</option>
            {canCreateLocal ? (
              <option value={NEW_LOCAL_ASSIGNMENT}>
                + New CornMark assignment…
              </option>
            ) : null}
            {assignments.map((a) => {
              const linked = linkedAssignmentIds.has(Number(a.id));
              const reason = linked
                ? "already a PDF assignment"
                : a.has_pdf_assignment
                  ? "already a PDF assignment"
                  : a.has_code_project
                    ? "already a project"
                    : a.has_quiz
                      ? "already a quiz"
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
            {hasLms
              ? canCreateLocal
                ? "PDF assignments link to an existing LMS assignment or a new CornMark assignment. LMS dates are shown in the course timezone."
                : "PDF assignments link to an existing LMS assignment; CornMark never creates assignments. LMS dates are shown in the course timezone."
              : "PDF assignments link to a CornMark assignment. Dates are shown in the course timezone."}
          </p>
          {isNewLocalAssignment(assignmentId) ? (
            <div className="mt-3">
              <LocalAssignmentFields
                idPrefix="pdf-new-assignment"
                name={newName}
                points={newPoints}
                onNameChange={setNewName}
                onPointsChange={setNewPoints}
              />
            </div>
          ) : null}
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
          <fieldset>
            <legend className="text-sm font-medium">Submission length</legend>
            <div className="mt-2 flex flex-col gap-2 text-sm">
              <label className="flex items-start gap-2">
                <input
                  type="radio"
                  name="pdf-submission-format"
                  value="variable"
                  checked={submissionFormat === "variable"}
                  onChange={() => setSubmissionFormat("variable")}
                  className="mt-1"
                />
                <span>
                  <span className="font-medium">Variable length</span> — students upload any PDF
                  and pick the pages for each question.
                </span>
              </label>
              <label className="flex items-start gap-2">
                <input
                  type="radio"
                  name="pdf-submission-format"
                  value="fixed"
                  checked={submissionFormat === "fixed"}
                  onChange={() => setSubmissionFormat("fixed")}
                  className="mt-1"
                />
                <span>
                  <span className="font-medium">Fixed length</span> — you provide a template
                  PDF; students download it, fill it in, and upload it without picking
                  pages. Uploads must match the template exactly.
                </span>
              </label>
            </div>
            <p className="mt-1 text-xs text-slate-500">
              This choice cannot be changed after creation.
            </p>
          </fieldset>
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

