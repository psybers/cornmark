import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import {
  ApiError,
  deletePdfAssignment,
  getCourse,
  getPdfAssignment,
  updatePdfAssignment,
  type PdfAssignment,
} from "../api/client";
import { CourseTabs } from "../components/CourseTabs";
import { MarkdownField } from "../components/MarkdownField";
import { PdfAssignmentGroupsPanel } from "../components/PdfAssignmentGroupsPanel";
import { ErrorState, LoadingState } from "../components/states";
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

const inputClass = "mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm";
const labelClass = "block text-sm font-medium";

export function PdfAssignmentPage() {
  usePageTitle("PDF assignment");
  const { courseId: courseIdParam, pdfId } = useParams<{
    courseId: string;
    pdfId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const pid = Number(pdfId ?? "");
  const navigate = useNavigate();

  const [pdf, setPdf] = useState<PdfAssignment | null>(null);
  const [courseName, setCourseName] = useState("");
  const [isStaff, setIsStaff] = useState(false);
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(pid)) return;
    try {
      const [p, c] = await Promise.all([getPdfAssignment(courseId, pid), getCourse(courseId)]);
      setPdf(p);
      setCourseName(c.name);
      setIsStaff(c.role === "instructor" || c.role === "ta");
      setLmsTimeZone(c.lms_time_zone ?? null);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load assignment."));
    }
  }, [courseId, pid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function handleDelete() {
    if (!pdf) return;
    setBusy(true);
    setError(null);
    try {
      await deletePdfAssignment(courseId, pdf.id, pdf.revision);
      void navigate(`/courses/${courseId}/pdf-assignments`);
    } catch (e) {
      setError(errorDetail(e, "Failed to delete assignment."));
      setBusy(false);
      setConfirmingDelete(false);
    }
  }

  if (error && !pdf) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!pdf) {
    return <LoadingState label="Loading assignment…" />;
  }

  return (
    <div className="space-y-6">
      <CourseTabs courseName={courseName} active="assignments" helpSlug="pdf-assignments-staff" />
      <div>
        <Link
          to={`/courses/${courseId}/pdf-assignments`}
          className="text-sm text-sky-700 hover:underline"
        >
          ← Assignments
        </Link>
        <div className="mt-1 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold text-slate-900">
            {pdf.assignment_name}
          </h1>
          <span className="text-sm text-slate-500">{pdf.points_possible} pts</span>
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Opens{" "}
          {pdf.effective_open_at
            ? formatDateTimeInTimeZone(pdf.effective_open_at, lmsTimeZone)
            : "anytime"}
          {" · due "}
          {pdf.effective_due_at
            ? formatDateTimeInTimeZone(pdf.effective_due_at, lmsTimeZone)
            : "no deadline"}
          {pdf.open_at || pdf.due_at ? " (overrides set)" : ""}
        </p>
        <nav aria-label="Assignment sections" className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-sm">
          <Link
            to={`/courses/${courseId}/pdf-assignments/${pdf.id}/outline`}
            className="text-sky-700 hover:underline"
          >
            Outline &amp; rubric →
          </Link>
          <Link
            to={`/courses/${courseId}/pdf-assignments/${pdf.id}/submissions`}
            className="text-sky-700 hover:underline"
          >
            Submissions →
          </Link>
          <Link
            to={`/courses/${courseId}/assignments/${pdf.assignment_id}/grading-matrix`}
            className="text-sky-700 hover:underline"
          >
            Grading →
          </Link>
          <Link
            to={`/courses/${courseId}/assignments/${pdf.assignment_id}/review`}
            className="text-sky-700 hover:underline"
          >
            Review &amp; export →
          </Link>
        </nav>
      </div>

      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      {isStaff ? (
        <PdfAssignmentSettingsForm
          courseId={courseId}
          pdf={pdf}
          timeZone={lmsTimeZone}
          onSaved={setPdf}
        />
      ) : (
        <p className="text-sm text-slate-600">{pdf.description}</p>
      )}

      {isStaff && pdf.group_submissions ? (
        <section aria-labelledby="pdf-groups-heading">
          <h2 id="pdf-groups-heading" className="text-lg font-semibold">
            Groups
          </h2>
          <PdfAssignmentGroupsPanel
            courseId={courseId}
            pdfId={pdf.id}
            maxSize={pdf.group_max_size}
            onChanged={() => void load()}
          />
        </section>
      ) : null}

      {isStaff && pdf.can_delete ? (
        <section className="rounded-lg border border-red-200 bg-red-50 p-4">
          <h2 className="text-sm font-semibold text-red-800">Danger zone</h2>
          {confirmingDelete ? (
            <div className="mt-2 flex items-center gap-3">
              <span className="text-sm text-red-800">
                Delete this assignment? Its outline, groups, and submissions are removed.
              </span>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleDelete()}
                className="rounded bg-red-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-red-800 disabled:opacity-50"
              >
                Confirm delete
              </button>
              <button
                type="button"
                onClick={() => setConfirmingDelete(false)}
                className="text-sm text-slate-600 hover:underline"
              >
                Keep
              </button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => setConfirmingDelete(true)}
              className="mt-2 rounded border border-red-300 px-3 py-1.5 text-sm font-medium text-red-700 hover:bg-red-100"
            >
              Delete assignment
            </button>
          )}
        </section>
      ) : null}
    </div>
  );
}

function PdfAssignmentSettingsForm({
  courseId,
  pdf,
  timeZone,
  onSaved,
}: {
  courseId: string;
  pdf: PdfAssignment;
  timeZone: string | null;
  onSaved: (pdf: PdfAssignment) => void;
}) {
  const [openAt, setOpenAt] = useState(
    pdf.open_at ? formatInTimeZone(pdf.open_at, timeZone) : "",
  );
  const [dueAt, setDueAt] = useState(
    pdf.due_at ? formatInTimeZone(pdf.due_at, timeZone) : "",
  );
  const [groupSubmissions, setGroupSubmissions] = useState(pdf.group_submissions);
  const [groupMaxSize, setGroupMaxSize] = useState(
    pdf.group_max_size === null ? "" : String(pdf.group_max_size),
  );
  const [description, setDescription] = useState(pdf.description);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedTick, setSavedTick] = useState(false);

  // Fields initialize from the loaded document and stay local afterwards:
  // a stale expected_revision returns 409 with input preserved rather than
  // silently discarding edits (PLAN.md §3 conflict rule).
  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    const maxSize = groupMaxSize.trim() === "" ? null : Number(groupMaxSize);
    if (
      groupSubmissions &&
      (maxSize === null ||
        !Number.isFinite(maxSize) ||
        !Number.isInteger(maxSize) ||
        maxSize < 2)
    ) {
      setError("Group max size (at least 2) is required when group submissions are enabled.");
      return;
    }
    setBusy(true);
    setError(null);
    setSavedTick(false);
    try {
      const saved = await updatePdfAssignment(courseId, pdf.id, {
        open_at: parseInTimeZone(openAt, timeZone),
        due_at: parseInTimeZone(dueAt, timeZone),
        group_submissions: groupSubmissions,
        group_max_size: groupSubmissions ? maxSize : null,
        description,
        expected_revision: pdf.revision,
      });
      onSaved(saved);
      setSavedTick(true);
    } catch (e) {
      setError(errorDetail(e, "Failed to save settings."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="pdf-settings-heading" className="space-y-3">
      <h2 id="pdf-settings-heading" className="text-lg font-semibold">
        Assignment settings
      </h2>
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="grid gap-4 rounded-lg border border-slate-200 bg-white p-4 sm:grid-cols-2"
      >
        {error ? (
          <p role="alert" className="text-sm text-red-700 sm:col-span-2">
            {error}
          </p>
        ) : null}
        {savedTick ? (
          <p role="status" className="text-sm text-emerald-700 sm:col-span-2">
            Settings saved.
          </p>
        ) : null}
        <div>
          <label htmlFor="pdfs-open" className={labelClass}>
            Opens at (blank = Canvas date)
          </label>
          <input
            id="pdfs-open"
            type="datetime-local"
            value={openAt}
            onChange={(e) => {
              setOpenAt(e.target.value);
              setSavedTick(false);
            }}
            className={inputClass}
          />
        </div>
        <div>
          <label htmlFor="pdfs-due" className={labelClass}>
            Due at (blank = Canvas date)
          </label>
          <input
            id="pdfs-due"
            type="datetime-local"
            value={dueAt}
            onChange={(e) => {
              setDueAt(e.target.value);
              setSavedTick(false);
            }}
            className={inputClass}
          />
        </div>
        <div className="sm:col-span-2">
          <label htmlFor="pdfs-description" className={labelClass}>
            Description (Markdown, shown to students)
          </label>
          <div className="mt-1">
            <MarkdownField
              id="pdfs-description"
              value={description}
              onChange={(v) => {
                setDescription(v);
                setSavedTick(false);
              }}
              rows={6}
              placeholder="What should students know about this assignment?"
            />
          </div>
        </div>
        <div className="sm:col-span-2 rounded border border-slate-200 p-3">
          <label className="flex items-center gap-2 text-sm font-medium">
            <input
              type="checkbox"
              checked={groupSubmissions}
              onChange={(e) => {
                setGroupSubmissions(e.target.checked);
                setSavedTick(false);
              }}
            />
            Group submissions
          </label>
          <p className="mt-1 text-xs text-slate-500">
            Students can form groups of up to the max size; a group submits one
            shared PDF and every member receives the group grade.
          </p>
          {groupSubmissions ? (
            <div className="mt-2">
              <label htmlFor="pdfs-group-max" className={labelClass}>
                Max group size
              </label>
              <input
                id="pdfs-group-max"
                type="number"
                min={2}
                step={1}
                value={groupMaxSize}
                onChange={(e) => {
                  setGroupMaxSize(e.target.value);
                  setSavedTick(false);
                }}
                className={`${inputClass} mt-1 w-32`}
              />
            </div>
          ) : null}
        </div>
        <div className="sm:col-span-2">
          <button
            type="submit"
            disabled={busy}
            className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800 disabled:opacity-50"
          >
            Save settings
          </button>
        </div>
      </form>
    </section>
  );
}
