import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";

import {
  ApiError,
  deletePdfAssignment,
  getCourse,
  getPdfAssignment,
  publishPdfAssignment,
  unpublishPdfAssignment,
  getPdfTemplate,
  pdfTemplateFileUrl,
  updatePdfAssignment,
  type PdfAssignment,
  type PdfTemplate,
} from "../api/client";
import { MarkdownField } from "../components/MarkdownField";
import { PdfAssignmentGroupsPanel } from "../components/PdfAssignmentGroupsPanel";
import {
  assessmentWindowPayload,
  RegradeWindowFields,
  windowModeFromAssessment,
  type RegradeWindowMode,
} from "../components/RegradeWindowFields";
import {
  LateSubmissionSettings,
  lateFormFromDocument,
  latePayloadFromForm,
  type LateSubmissionFormValue,
} from "../components/LateSubmissionSettings";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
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
  const [isStaff, setIsStaff] = useState(false);
  const [isInstructor, setIsInstructor] = useState(false);
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [confirmingUnpublish, setConfirmingUnpublish] = useState(false);
  const [publishError, setPublishError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(pid)) return;
    try {
      const [p, c] = await Promise.all([getPdfAssignment(courseId, pid), getCourse(courseId)]);
      setPdf(p);
      setIsStaff(c.role === "instructor" || c.role === "ta");
      setIsInstructor(c.role === "instructor");
      setLmsTimeZone(c.lms_time_zone ?? null);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load assignment."));
    }
  }, [courseId, pid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function handlePublish() {
    if (!pdf) return;
    setBusy(true);
    setPublishError(null);
    try {
      setPdf(await publishPdfAssignment(courseId, pdf.id, pdf.revision));
    } catch (e) {
      setPublishError(errorDetail(e, "Failed to publish assignment."));
    } finally {
      setBusy(false);
    }
  }

  async function handleUnpublish() {
    if (!pdf) return;
    setBusy(true);
    setPublishError(null);
    setConfirmingUnpublish(false);
    try {
      setPdf(await unpublishPdfAssignment(courseId, pdf.id, pdf.revision));
    } catch (e) {
      setPublishError(errorDetail(e, "Failed to unpublish assignment."));
      // A submission may have landed since load — refetch so the UI
      // reflects the server's submission-work guard.
      void load();
    } finally {
      setBusy(false);
    }
  }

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
      <div>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold text-slate-900">Settings</h1>
          <span className="text-sm text-slate-500">{pdf.points_possible} pts</span>
          <span
            className={`rounded px-2 py-0.5 text-xs font-medium ${
              pdf.state === "published"
                ? "bg-emerald-100 text-emerald-800"
                : "bg-slate-100 text-slate-600"
            }`}
          >
            {pdf.state === "published" ? "Published" : "Draft"}
          </span>
        </div>
        <p className="mt-1 text-sm text-slate-600">
          {pdf.state === "draft"
            ? "Draft — hidden from learners until published. "
            : ""}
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
        {isStaff ? (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            {pdf.state === "draft" ? (
              <button
                type="button"
                disabled={busy}
                onClick={() => void handlePublish()}
                className="rounded bg-emerald-700 px-4 py-2 text-sm font-medium text-white hover:bg-emerald-800 disabled:opacity-50"
              >
                Publish assignment
              </button>
            ) : !pdf.can_unpublish ? null : confirmingUnpublish ? (
              <span className="flex items-center gap-2 text-sm">
                <span className="text-amber-700">
                  Unpublish? Learners lose access; blocked once submissions exist.
                </span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleUnpublish()}
                  className="font-medium text-amber-700 hover:underline"
                >
                  Confirm
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmingUnpublish(false)}
                  className="text-slate-600 hover:underline"
                >
                  Cancel
                </button>
              </span>
            ) : (
              <button
                type="button"
                disabled={busy}
                onClick={() => setConfirmingUnpublish(true)}
                className="rounded border border-amber-600 px-3 py-1.5 text-sm font-medium text-amber-700 hover:bg-amber-50 disabled:opacity-50"
              >
                Unpublish
              </button>
            )}
          </div>
        ) : null}
        {publishError ? (
          <p role="alert" className="mt-2 text-sm text-red-700">
            {publishError}
          </p>
        ) : null}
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

      {isInstructor && pdf.submission_format === "fixed" ? (
        <FixedTemplateSection courseId={courseId} pdfId={pdf.id} />
      ) : null}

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

/** Fixed-length template status card (M9, ADR 0119): whether the blank
 * template is configured, a link to the region-marking page, and the
 * template PDF download. */
function FixedTemplateSection({
  courseId,
  pdfId,
}: {
  courseId: string;
  pdfId: number;
}) {
  const [template, setTemplate] = useState<PdfTemplate | null>(null);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getPdfTemplate(courseId, pdfId)
      .then((tpl) => {
        if (!cancelled) setTemplate(tpl);
      })
      .catch((e) => {
        if (cancelled) return;
        if (e instanceof ApiError && e.status === 404) setMissing(true);
        else setError("Failed to load template status.");
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, pdfId]);

  const rev = template?.current_revision ?? null;
  return (
    <section
      aria-labelledby="pdf-template-heading"
      className="space-y-2 rounded-lg border border-slate-200 bg-white p-4"
    >
      <h2 id="pdf-template-heading" className="font-semibold">
        Fixed-length template
      </h2>
      {error ? (
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : rev ? (
        <p className="text-sm text-slate-600">
          Template configured — revision {rev.revision}, {rev.page_count}{" "}
          pages. Student uploads must match this page count and page
          sizes exactly.
        </p>
      ) : missing ? (
        <p className="text-sm text-amber-700">
          No template uploaded yet — students cannot submit until one is
          configured.
        </p>
      ) : (
        <p className="text-sm text-slate-500">Loading template status…</p>
      )}
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <Link
          to={`/courses/${courseId}/pdf-assignments/${pdfId}/template`}
          className="rounded bg-sky-700 px-3 py-1.5 font-medium text-white hover:bg-sky-800"
        >
          {rev ? "Edit template regions" : "Upload template"}
        </Link>
        {rev ? (
          <a
            href={pdfTemplateFileUrl(courseId, pdfId)}
            className="text-sky-700 underline underline-offset-2"
          >
            Download template PDF
          </a>
        ) : null}
      </div>
    </section>
  );
}


const PDF_SETTINGS_FIELD_TARGETS = {
  open_at: { id: "pdfs-open", label: "Opens at" },
  due_at: { id: "pdfs-due", label: "Due at" },
  description: { id: "pdfs-description", label: "Description" },
  group_submissions: { id: "pdfs-group-submissions", label: "Group submissions" },
  group_max_size: { id: "pdfs-group-max", label: "Max group size" },
  regrade_request_window_days: {
    id: "pdf-regrade-window-days",
    label: "Days after grade release",
  },
  regrade_request_window_unlimited: {
    id: "pdf-regrade-window-mode",
    label: "Regrade request window",
  },
  late_cutoff_at: { id: "pdf-late-late-cutoff", label: "Late submission cutoff" },
  late_penalty: { id: "pdf-late-late-penalty", label: "Late submission penalty" },
} satisfies FieldErrorTargets;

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
  const [windowMode, setWindowMode] = useState<RegradeWindowMode>(() =>
    windowModeFromAssessment(
      pdf.regrade_request_window_days,
      pdf.regrade_request_window_unlimited,
    ),
  );
  const [windowDays, setWindowDays] = useState(
    pdf.regrade_request_window_days === null
      ? ""
      : String(pdf.regrade_request_window_days),
  );
  const [late, setLate] = useState<LateSubmissionFormValue>(() =>
    lateFormFromDocument(pdf, timeZone),
  );
  const [busy, setBusy] = useState(false);
  const {
    fieldErrors,
    formError,
    setLocalFieldError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Failed to save settings.");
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
      setLocalFieldError(
        "group_max_size",
        "Enter a whole-number maximum group size of at least 2.",
      );
      return;
    }
    const windowPayload = assessmentWindowPayload(windowMode, windowDays);
    if (windowPayload === null) {
      setLocalFieldError(
        "regrade_request_window_days",
        "Enter a whole number of days (0 or more).",
      );
      return;
    }
    setBusy(true);
    clearErrors();
    setSavedTick(false);
    try {
      const saved = await updatePdfAssignment(courseId, pdf.id, {
        open_at: parseInTimeZone(openAt, timeZone),
        due_at: parseInTimeZone(dueAt, timeZone),
        group_submissions: groupSubmissions,
        group_max_size: groupSubmissions ? maxSize : null,
        description,
        ...windowPayload,
        ...latePayloadFromForm(late, timeZone),
        expected_revision: pdf.revision,
      });
      onSaved(saved);
      setSavedTick(true);
    } catch (e) {
      applyApiError(e, PDF_SETTINGS_FIELD_TARGETS, "Failed to save settings.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="space-y-3">
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="grid gap-4 rounded-lg border border-slate-200 bg-white p-4 sm:grid-cols-2"
      >
        <div className="sm:col-span-2">
          <FieldErrorSummary errors={fieldErrors} targets={PDF_SETTINGS_FIELD_TARGETS} />
          <FormError message={formError} className="mt-3 text-sm text-red-700" />
        </div>
        {savedTick ? (
          <p role="status" className="text-sm text-emerald-700 sm:col-span-2">
            Settings saved.
          </p>
        ) : null}
        <div>
          <label htmlFor="pdfs-open" className={labelClass}>
            Opens at (blank = LMS date)
          </label>
          <input
            id="pdfs-open"
            type="datetime-local"
            value={openAt}
            onChange={(e) => {
              setOpenAt(e.target.value);
              setSavedTick(false);
              clearFieldError("open_at");
            }}
            {...fieldErrorProps("pdfs-open", fieldErrors.open_at)}
            className={inputClass}
          />
          <FieldErrors id="pdfs-open" messages={fieldErrors.open_at} />
        </div>
        <div>
          <label htmlFor="pdfs-due" className={labelClass}>
            Due at (blank = LMS date)
          </label>
          <input
            id="pdfs-due"
            type="datetime-local"
            value={dueAt}
            onChange={(e) => {
              setDueAt(e.target.value);
              setSavedTick(false);
              clearFieldError("due_at");
            }}
            {...fieldErrorProps("pdfs-due", fieldErrors.due_at)}
            className={inputClass}
          />
          <FieldErrors id="pdfs-due" messages={fieldErrors.due_at} />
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
                clearFieldError("description");
              }}
              ariaInvalid={Boolean(fieldErrors.description?.length)}
              ariaDescribedby={fieldErrors.description?.length ? "pdfs-description-error" : undefined}
              rows={6}
              placeholder="What should students know about this assignment?"
            />
            <FieldErrors id="pdfs-description" messages={fieldErrors.description} />
          </div>
        </div>
        <div className="sm:col-span-2 rounded border border-slate-200 p-3">
          <label className="flex items-center gap-2 text-sm font-medium">
            <input
              id="pdfs-group-submissions"
              type="checkbox"
              checked={groupSubmissions}
              onChange={(e) => {
                setGroupSubmissions(e.target.checked);
                setSavedTick(false);
                clearFieldError("group_submissions");
              }}
              {...fieldErrorProps("pdfs-group-submissions", fieldErrors.group_submissions)}
            />
            Group submissions
          </label>
          <FieldErrors id="pdfs-group-submissions" messages={fieldErrors.group_submissions} />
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
                  clearFieldError("group_max_size");
                }}
                {...fieldErrorProps("pdfs-group-max", fieldErrors.group_max_size)}
                className={`${inputClass} mt-1 w-32`}
              />
              <FieldErrors id="pdfs-group-max" messages={fieldErrors.group_max_size} />
            </div>
          ) : null}
        </div>
        <RegradeWindowFields
          idPrefix="pdf-regrade-window"
          mode={windowMode}
          days={windowDays}
          onModeChange={(mode) => {
            setWindowMode(mode);
            setSavedTick(false);
            clearFieldError("regrade_request_window_unlimited");
          }}
          onDaysChange={(value) => {
            setWindowDays(value);
            setSavedTick(false);
            clearFieldError("regrade_request_window_days");
          }}
          modeErrors={fieldErrors.regrade_request_window_unlimited}
          daysErrors={fieldErrors.regrade_request_window_days}
        />
        {dueAt || pdf.effective_due_at ? (
          <div className="sm:col-span-2">
            <LateSubmissionSettings
              idPrefix="pdf-late"
              value={late}
              onChange={(next) => {
                setLate(next);
                setSavedTick(false);
                clearFieldError("late_cutoff_at");
                clearFieldError("late_penalty");
              }}
              cutoffErrors={fieldErrors.late_cutoff_at}
              penaltyErrors={fieldErrors.late_penalty}
            />
          </div>
        ) : null}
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
