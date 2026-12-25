import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import {
  ApiError,
  createLocalAssignment,
  createPdfAssignment,
  getCourse,
  listAllAssignments,
  listAllCourses,
  listPdfAssignments,
  type Assignment,
  type PdfAssignment,
  type PdfAssignmentListItem,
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
import { StatusBadge } from "../components/StatusBadge";
import { SubmissionProgress } from "../components/SubmissionProgress";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { deriveDisplayState, displayStateLabel } from "../lib/displayState";
import { formatDateTimeInTimeZone, formatInTimeZone, parseInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { ModalDialog } from "../components/ModalDialog";
import { DuplicatePdfAssignmentDialog } from "../components/DuplicatePdfAssignmentDialog";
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

export function PdfAssignmentsPage() {
  usePageTitle("Assignments");
  const { courseId } = useParams<{ courseId: string }>();
  const navigate = useNavigate();
  const [assignments, setAssignments] = useState<PdfAssignmentListItem[] | null>(null);
  const [courses, setCourses] = useState<DuplicationCourseRow[] | null>(null);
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
  const [showDuplicate, setShowDuplicate] = useState(false);
  const [exportRef, setExportRef] = useState<ExportableAssessment[] | null>(null);
  const initialAssignmentId = searchParams.get("assignment") ?? undefined;

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const [course, pdfs, a, courseRows] = await Promise.all([
        getCourse(courseId),
        listPdfAssignments(courseId),
        listAllAssignments(courseId),
        listAllCourses(),
      ]);
      setAssignments(pdfs);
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
    return (
      <PageState title="Assignments">
        <ErrorState detail={error} onRetry={() => void load()} />
      </PageState>
    );
  }
  if (!assignments) {
    return (
      <PageState title="Assignments">
        <LoadingState label="Loading assignments…" />
      </PageState>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Assignments"
        description="Students upload a single PDF per attempt; instructors set the outline, rubric, and grading."
        actions={
          isStaff ? (
            <>
              <DuplicateAction onClick={() => setShowDuplicate(true)} />
              <Button variant="primary" size="lg"
                onClick={() => setShowCreate(true)}
              >
                New assignment
              </Button>
            </>
          ) : null
        }
      />

      {error ? (
        <InlineError>{error}</InlineError>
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
            void navigate(`/courses/${courseId}/assignments/${pdf.assignment_id}`);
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
        <DuplicatePdfAssignmentDialog
          currentCourseId={courseId}
          courses={courses ?? []}
          onCancel={() => setShowDuplicate(false)}
          onImported={load}
          onDuplicated={(pdf, targetCourseId) => {
            setShowDuplicate(false);
            void navigate(`/courses/${targetCourseId}/assignments/${pdf.assignment_id}`);
          }}
        />
      ) : null}

      {assignments.length === 0 ? (
        <EmptyState
          title="No assignments yet"
          description={
            isStaff
              ? "Create an assignment to grade PDF uploads for an LMS assignment."
              : "No assignments have been configured for this course."
          }
        />
      ) : (
        <ScrollRegion label="PDF assignments table" className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Assignment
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
              {assignments.map((p) => {
                const lmsAssignment = assignmentById.get(p.assignment_id);
                const open = p.open_at ?? p.effective_open_at;
                const due = p.due_at ?? p.effective_due_at;
                const ds = deriveDisplayState(p.state === "published", open, due);
                return (
                  <tr key={p.id} className="border-b border-slate-100 last:border-0">
                    <td className="px-3 py-2">
                      <InlineRouterLink
                        to={`/courses/${courseId}/assignments/${p.assignment_id}`}
                      >
                        {p.assignment_name}
                      </InlineRouterLink>
                      <StatusBadge state={ds} className="ml-2">
                        {displayStateLabel(ds)}
                      </StatusBadge>
                    </td>
                    <td className="px-3 py-2">{formatPoints(p.points_possible)}</td>
                    <td className="px-3 py-2 text-slate-600">
                      {`${open ? formatDateTimeInTimeZone(open, lmsTimeZone) : "—"} / ${due ? formatDateTimeInTimeZone(due, lmsTimeZone) : "—"}`}
                    </td>
                    <td className="px-3 py-2">
                      <span className="flex gap-3">
                        <PhaseLink
                          to={`/courses/${courseId}/assignments/${p.assignment_id}/outline`}
                        >
                          Outline
                        </PhaseLink>
                      {role === "instructor" ? (
                        <Button
                          variant="text"
                          size="sm"
                          onClick={() => setExportRef([{
                            kind: "pdf_assignment",
                            id: Number(p.id),
                            assignment_id: Number(p.assignment_id),
                            name: p.assignment_name,
                            points_possible: p.points_possible,
                          }])}
                        >
                          Export
                        </Button>
                      ) : null}
                        <PhaseLink
                          to={`/courses/${courseId}/assignments/${p.assignment_id}/submissions`}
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
                    <td className="px-3 py-2 whitespace-nowrap">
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
        </ScrollRegion>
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
  onCreated: (pdf: PdfAssignment) => void;
}


const CREATE_PDF_FIELD_TARGETS = {
  assignment_id: { id: "pdf-assignment", label: "Assignment" },
  name: { id: "pdf-new-assignment-name", label: "Assignment name" },
  points_possible: { id: "pdf-new-assignment-points", label: "Points possible" },
  open_at: { id: "pdf-open-at", label: "Opens at" },
  due_at: { id: "pdf-due-at", label: "Due at" },
  group_submissions: { id: "pdf-group-submissions", label: "Group submissions" },
  group_max_size: { id: "pdf-group-max", label: "Max group size" },
  description: { id: "pdf-description", label: "Description" },
  submission_format: { id: "pdf-submission-format-variable", label: "Submission length" },
} satisfies FieldErrorTargets;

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
  const {
    fieldErrors,
    formError,
    setFieldErrors,
    setLocalFieldError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Failed to create assignment.");

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const maxSize = groupMaxSize.trim() === "" ? null : Number(groupMaxSize);
    if (
      groupSubmissions &&
      (maxSize === null || !Number.isFinite(maxSize) || !Number.isInteger(maxSize))
    ) {
      setLocalFieldError(
        "group_max_size",
        "Enter a whole-number maximum group size of at least 2.",
      );
      return;
    }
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
      applyApiError(e, CREATE_PDF_FIELD_TARGETS, "Failed to create assignment.");
      setSubmitting(false);
    }
  }

  return (
    <ModalDialog
      ariaLabelledBy="create-pdf-assignment-title"
      className="w-full max-w-3xl"
      onClose={onCancel}
    >
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="space-y-4"
      >
        <h2 id="create-pdf-assignment-title" className="text-lg font-semibold">New assignment</h2>
        <FieldErrorSummary errors={fieldErrors} targets={CREATE_PDF_FIELD_TARGETS} />
        <FormError message={formError} className="text-sm text-red-700" />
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
                clearFieldError("assignment_id");
                const selected = assignments.find((a) => a.id === e.target.value);
                // Prefill the assignment window from the LMS assignment's
                // availability dates, shown in the course timezone like
                // LMS; leave fields untouched when unset.
                if (selected?.unlock_at) setOpenAt(formatInTimeZone(selected.unlock_at, timeZone));
                if (selected?.due_at) setDueAt(formatInTimeZone(selected.due_at, timeZone));
              }}
              {...fieldErrorProps("pdf-assignment", fieldErrors.assignment_id)}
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
                  ? "already a direct-upload assignment"
                  : a.has_pdf_assignment
                    ? "already a direct-upload assignment"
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
                    {a.name} ({formatPoints(a.points_possible)}){reason ? ` — ${reason}` : ""}
                  </option>
                );
              })}
            </select>
            <FieldErrors id="pdf-assignment" messages={fieldErrors.assignment_id} />
            <p className="mt-1 text-xs text-slate-600">
              {hasLms
                ? canCreateLocal
                  ? "Direct-upload assignments link to an existing LMS assignment or a new CornMark assignment. LMS dates are shown in the course timezone."
                  : "Direct-upload assignments link to an existing LMS assignment; CornMark never creates LMS assignments. LMS dates are shown in the course timezone."
                : "Direct-upload assignments link to a CornMark assignment. Dates are shown in the course timezone."}
            </p>
            {isNewLocalAssignment(assignmentId) ? (
              <div className="mt-3">
                <LocalAssignmentFields
                  idPrefix="pdf-new-assignment"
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
            <label htmlFor="pdf-open-at" className="block text-sm font-medium">
              Opens at (optional)
            </label>
            <input
              id="pdf-open-at"
              type="datetime-local"
              value={openAt}
              onChange={(e) => {
                setOpenAt(e.target.value);
                clearFieldError("open_at");
              }}
              {...fieldErrorProps("pdf-open-at", fieldErrors.open_at)}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id="pdf-open-at" messages={fieldErrors.open_at} />
          </div>
          <div>
            <label htmlFor="pdf-due-at" className="block text-sm font-medium">
              Due at (optional)
            </label>
            <input
              id="pdf-due-at"
              type="datetime-local"
              value={dueAt}
              onChange={(e) => {
                setDueAt(e.target.value);
                clearFieldError("due_at");
              }}
              {...fieldErrorProps("pdf-due-at", fieldErrors.due_at)}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id="pdf-due-at" messages={fieldErrors.due_at} />
          </div>
          <div className="rounded border border-slate-200 p-3 sm:col-span-2">
            <fieldset>
              <legend className="text-sm font-medium">Submission length</legend>
              <div className="mt-2 flex flex-col gap-2 text-sm">
                <label className="flex items-start gap-2">
                  <input
                    id="pdf-submission-format-variable"
                    type="radio"
                    name="pdf-submission-format"
                    value="variable"
                    checked={submissionFormat === "variable"}
                    onChange={() => {
                      setSubmissionFormat("variable");
                      clearFieldError("submission_format");
                    }}
                    {...fieldErrorProps("pdf-submission-format-variable", fieldErrors.submission_format)}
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
                    onChange={() => {
                      setSubmissionFormat("fixed");
                      clearFieldError("submission_format");
                    }}
                    {...fieldErrorProps("pdf-submission-format-variable", fieldErrors.submission_format)}
                    className="mt-1"
                  />
                  <span>
                    <span className="font-medium">Fixed length</span> — you provide a template
                    PDF; students download it, fill it in, and upload it without picking
                    pages. Uploads must match the template exactly.
                  </span>
                </label>
              </div>
              <FieldErrors id="pdf-submission-format-variable" messages={fieldErrors.submission_format} />
              <p className="mt-1 text-xs text-slate-600">
                This choice cannot be changed after creation.
              </p>
            </fieldset>
          </div>
          <div className="rounded border border-slate-200 p-3 sm:col-span-2">
            <label className="flex items-center gap-2 text-sm font-medium">
              <input
                id="pdf-group-submissions"
                type="checkbox"
                checked={groupSubmissions}
                onChange={(e) => {
                  setGroupSubmissions(e.target.checked);
                  clearFieldError("group_submissions");
                }}
                {...fieldErrorProps("pdf-group-submissions", fieldErrors.group_submissions)}
              />
              Group submissions
            </label>
            <FieldErrors id="pdf-group-submissions" messages={fieldErrors.group_submissions} />
            <p className="mt-1 text-xs text-slate-600">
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
                  onChange={(e) => {
                    setGroupMaxSize(e.target.value);
                    clearFieldError("group_max_size");
                  }}
                  {...fieldErrorProps("pdf-group-max", fieldErrors.group_max_size)}
                  className="mt-1 w-32 rounded border border-slate-300 px-2 py-1.5 text-sm"
                />
                <FieldErrors id="pdf-group-max" messages={fieldErrors.group_max_size} />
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
              onChange={(e) => {
                setDescription(e.target.value);
                clearFieldError("description");
              }}
              {...fieldErrorProps("pdf-description", fieldErrors.description)}
              rows={4}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id="pdf-description" messages={fieldErrors.description} />
          </div>
        </div>
        <div className="flex gap-2">
          <Button
            variant="primary"
            size="lg"
            type="submit"
            disabled={submitting || !assignmentId}
          >
            {submitting ? "Creating…" : "Create assignment"}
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

