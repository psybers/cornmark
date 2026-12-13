import { useEffect, useState, type FormEvent } from "react";

import {
  ApiError,
  duplicatePdfAssignment,
  listAllAssignments,
  listAllCourses,
  listPdfAssignments,
  type Assignment,
  type PdfAssignment,
  type PdfAssignmentListItem,
} from "../api/client";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "./formErrors";
import { ModalDialog } from "./ModalDialog";
import { Button } from "./Button";
import { formatPoints } from "../lib/points";

type CourseRow = {
  id: string;
  name: string;
  role: string | null;
};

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


const DUPLICATE_PDF_FIELD_TARGETS = {
  source_pdf_assignment_id: { id: "dup-pdf-source-assignment", label: "PDF assignment to copy" },
  assignment_id: { id: "dup-target-assignment", label: "LMS assignment" },
} satisfies FieldErrorTargets;

interface DuplicatePdfAssignmentDialogProps {
  /** Course whose page the dialog was opened from; preselected as both
   * the source and target course (the common same-course case). */
  currentCourseId: string;
  onCancel: () => void;
  onDuplicated: (pdf: PdfAssignment, targetCourseId: string) => void;
}

/** Inline "Duplicate assignment" panel: pick any course → one of its
 * PDF assignments → the target course → one of its LMS assignments. Only the
 * draft setup is copied; submissions and history never are. */
export function DuplicatePdfAssignmentDialog({
  currentCourseId,
  onCancel,
  onDuplicated,
}: DuplicatePdfAssignmentDialogProps) {
  const [courses, setCourses] = useState<CourseRow[] | null>(null);
  const [sourceCourseId, setSourceCourseId] = useState(currentCourseId);
  const [sourcePdfs, setSourcePdfs] = useState<PdfAssignmentListItem[] | null>(null);
  const [sourcePdfId, setSourcePdfId] = useState("");
  const [targetCourseId, setTargetCourseId] = useState(currentCourseId);
  const [assignments, setAssignments] = useState<Assignment[] | null>(null);
  const [assignmentId, setAssignmentId] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const {
    fieldErrors,
    formError,
    setFormError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Failed to duplicate.");

  useEffect(() => {
    let cancelled = false;
    listAllCourses()
      .then((rows) => {
        if (!cancelled) {
          setCourses(
            rows
              .filter((c) => c.role === "instructor")
              .map((c) => ({ id: String(c.id), name: c.name, role: c.role })),
          );
        }
      })
      .catch((e) => {
        if (!cancelled) setFormError(errorDetail(e, "Failed to load courses."));
      });
    return () => {
      cancelled = true;
    };
  }, [setFormError]);

  useEffect(() => {
    if (!sourceCourseId) return;
    let cancelled = false;
    listPdfAssignments(sourceCourseId)
      .then((rows) => {
        if (!cancelled) setSourcePdfs(rows);
      })
      .catch((e) => {
        if (!cancelled) setFormError(errorDetail(e, "Failed to load PDF assignments."));
      });
    return () => {
      cancelled = true;
    };
  }, [sourceCourseId, setFormError]);

  useEffect(() => {
    if (!targetCourseId) return;
    let cancelled = false;
    listAllAssignments(targetCourseId)
      .then((rows) => {
        if (!cancelled) setAssignments(rows);
      })
      .catch((e) => {
        if (!cancelled) setFormError(errorDetail(e, "Failed to load assignments."));
      });
    return () => {
      cancelled = true;
    };
  }, [targetCourseId, setFormError]);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!sourcePdfId || !assignmentId || !targetCourseId) return;
    setSubmitting(true);
    clearErrors();
    try {
      const pdf = await duplicatePdfAssignment(targetCourseId, {
        source_pdf_assignment_id: Number(sourcePdfId),
        assignment_id: Number(assignmentId),
      });
      onDuplicated(pdf, targetCourseId);
    } catch (e) {
      applyApiError(e, DUPLICATE_PDF_FIELD_TARGETS, "Failed to duplicate PDF assignment.");
      setSubmitting(false);
    }
  }

  const canSubmit =
    !submitting &&
    sourcePdfId !== "" &&
    assignmentId !== "" &&
    sourcePdfs !== null &&
    assignments !== null;

  return (
    <ModalDialog
      ariaLabelledBy="duplicate-pdf-title"
      className="w-full max-w-3xl"
      onClose={onCancel}
    >
      <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
      <div>
        <h2 id="duplicate-pdf-title" className="text-lg font-semibold">
          Duplicate a PDF assignment
        </h2>
        <p className="mt-1 text-sm text-slate-600">
          Copies the assignment's settings, outline, rubrics, and fixed-length
          template (when present) into a new draft PDF assignment. Submissions,
          grades, groups, and history are never copied.
        </p>
      </div>
      <FieldErrorSummary errors={fieldErrors} targets={DUPLICATE_PDF_FIELD_TARGETS} />
      <FormError message={formError} className="text-sm text-red-700" />
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <label htmlFor="dup-source-course" className="block text-sm font-medium">
            Source course
          </label>
          <select
            id="dup-source-course"
            required
            value={sourceCourseId}
            onChange={(e) => {
              const value = e.target.value;
              if (value === sourceCourseId) return;
              setSourceCourseId(value);
              setSourcePdfs(null);
              setSourcePdfId("");
            }}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            {(courses ?? []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="dup-pdf-source-assignment" className="block text-sm font-medium">
            PDF assignment to copy
          </label>
          <select
            id="dup-pdf-source-assignment"
            required
            value={sourcePdfId}
            onChange={(e) => {
              setSourcePdfId(e.target.value);
              clearFieldError("source_pdf_assignment_id");
            }}
            {...fieldErrorProps("dup-pdf-source-assignment", fieldErrors.source_pdf_assignment_id)}
            disabled={sourcePdfs === null}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50"
          >
            <option value="">
              {sourcePdfs === null ? "Loading…" : "Select a PDF assignment…"}
            </option>
            {(sourcePdfs ?? []).map((p) => (
              <option key={p.id} value={p.id}>
                {p.assignment_name} ({p.state === "published" ? "published" : "draft"})
              </option>
            ))}
          </select>
          <FieldErrors id="dup-pdf-source-assignment" messages={fieldErrors.source_pdf_assignment_id} />
          {sourcePdfs !== null && sourcePdfs.length === 0 ? (
            <p className="mt-1 text-xs text-slate-600">
              This course has no PDF assignments to copy.
            </p>
          ) : null}
        </div>
        <div>
          <label htmlFor="dup-target-course" className="block text-sm font-medium">
            Target course
          </label>
          <select
            id="dup-target-course"
            required
            value={targetCourseId}
            onChange={(e) => {
              const value = e.target.value;
              if (value === targetCourseId) return;
              setTargetCourseId(value);
              setAssignments(null);
              setAssignmentId("");
            }}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
          >
            {(courses ?? []).map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="dup-target-assignment" className="block text-sm font-medium">
            LMS assignment
          </label>
          <select
            id="dup-target-assignment"
            required
            value={assignmentId}
            onChange={(e) => {
              setAssignmentId(e.target.value);
              clearFieldError("assignment_id");
            }}
            {...fieldErrorProps("dup-target-assignment", fieldErrors.assignment_id)}
            disabled={assignments === null}
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50"
          >
            <option value="">
              {assignments === null ? "Loading…" : "Select an assignment…"}
            </option>
            {(assignments ?? []).map((a) => {
              const linked = a.has_pdf_assignment;
              const project = a.has_code_project;
              const exam = a.has_template;
              const quiz = a.has_quiz;
              const reason = linked
                ? "already a PDF assignment"
                : project
                  ? "already a code project"
                  : exam
                    ? "already an exam"
                    : quiz
                      ? "already a quiz"
                      : null;
              return (
                <option key={a.id} value={a.id} disabled={reason !== null}>
                  {a.name} ({formatPoints(a.points_possible)}){reason ? ` — ${reason}` : ""}
                </option>
              );
            })}
          </select>
          <FieldErrors id="dup-target-assignment" messages={fieldErrors.assignment_id} />
          <p className="mt-1 text-xs text-slate-600">
            The new PDF assignment links to an existing LMS assignment; CornMark never creates
            assignments. Copied outline points must be rebalanced to match the assignment before
            publishing.
          </p>
        </div>
      </div>
      <div className="flex gap-2">
        <Button
          variant="primary"
          size="lg"
          type="submit"
          disabled={!canSubmit}
        >
          {submitting ? "Duplicating…" : "Duplicate assignment"}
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
