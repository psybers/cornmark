import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useParams } from "react-router";

import {
  getLearnerPdfFilePageText,
  ApiError,
  getLearnerPdfAssignment,
  learnerPdfSubmissionFileUrl,
  learnerPdfTemplateFileUrl,
  uploadLearnerPdfSubmission,
  type LearnerPdfAssignmentDetail,
  type LearnerPdfSubmission,
  type SubmissionVersion,
} from "../api/client";
import { AnnotationMarkdown } from "../components/AnnotationMarkdown";
import { FilePicker } from "../components/FilePicker";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
import { HelpLink } from "../components/HelpLink";
import { LearnerPdfGradesSection } from "../components/LearnerPdfGradesSection";
import { LearnerPdfGroupSection } from "../components/LearnerPdfGroupSection";
import { LearnerPdfSelectionsSection } from "../components/LearnerPdfSelectionsSection";
import {
  PageTextTranscript,
  usePageTextDocument,
} from "../components/PageTextTranscript";
import { NewTabLink } from "../components/NewTabLink";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { StatusText } from "../components/StatusText";
import { pdfSubmissionAvailability } from "../lib/submissionAvailability";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { InlineLink } from "../components/InlineLink";
import { formatPoints } from "../lib/points";
import { useObserverContext } from "../lib/observer";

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

function formatFileSizeLimit(bytes: number): string {
  const mebibytes = bytes / (1024 * 1024);
  if (Number.isInteger(mebibytes)) {
    return `${mebibytes.toLocaleString()} MiB`;
  }
  return `${bytes.toLocaleString()} bytes`;
}

/** submission_detail is a loosely-typed dict in the contract; the backend
 * shape is the learner submission document (versions newest-first). */
function asSubmissionDetail(raw: unknown): LearnerPdfSubmission | null {
  if (raw === null || typeof raw !== "object") return null;
  const doc = raw as LearnerPdfSubmission;
  return Array.isArray(doc.versions) ? doc : null;
}

export function LearnerPdfAssignmentPage() {
  const { courseId = "", pdfId = "" } = useParams<{
    courseId: string;
    pdfId: string;
  }>();
  const pid = Number(pdfId);

  const [pdf, setPdf] = useState<LearnerPdfAssignmentDetail | null>(null);
  usePageTitle(pdf ? `${pdf.name} — Assignment` : "Assignment");
  const [error, setError] = useState<string | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [fileName, setFileName] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [uploadNotice, setUploadNotice] = useState<string | null>(null);

  // LA-01: per-page text transcript of the active attempt's first file —
  // the same document the page-selection thumbnails render.
  const activeFileId = (() => {
    if (!pdf) return null;
    const detail = asSubmissionDetail(pdf.submission_detail);
    return detail?.versions?.[0]?.files?.[0]?.id ?? null;
  })();
  const pageTextFetcher = useCallback(() => {
    if (!courseId || activeFileId === null) {
      return Promise.reject(new Error("no file"));
    }
    return getLearnerPdfFilePageText(courseId, pid, activeFileId);
  }, [courseId, pid, activeFileId]);
  const { doc: pageTextDoc, error: pageTextError } = usePageTextDocument(
    activeFileId !== null ? pageTextFetcher : null,
    [activeFileId],
  );
  const fieldTargets: FieldErrorTargets = {
    file: { id: "pdf-submission-file", label: "PDF file" },
  };
  const {
    fieldErrors,
    formError,
    clearFieldError,
    setLocalFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Upload failed.");
  const [now] = useState(() => Date.now());
  const observer = useObserverContext();

  const load = useCallback(async () => {
    if (!courseId || !Number.isInteger(pid)) return;
    try {
      setPdf(await getLearnerPdfAssignment(courseId, pid));
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load assignment."));
    }
  }, [courseId, pid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!pdf || !file || !courseId || !Number.isInteger(pid)) return;
    if (file.size > pdf.max_file_bytes) {
      setLocalFieldError(
        "file",
        `This file is ${formatFileSizeLimit(file.size)}; the maximum is ${formatFileSizeLimit(pdf.max_file_bytes)}. Choose a smaller PDF.`,
      );
      return;
    }
    setSubmitting(true);
    clearErrors();
    setUploadNotice(null);
    try {
      await uploadLearnerPdfSubmission(courseId, pid, file);
      // Clear the picker only on success — a failed upload keeps the
      // selected file so the student can fix and retry without re-picking.
      setFile(null);
      setFileName("");
      setUploadNotice(
        "Upload complete — your submission was received and appears in the submission history.",
      );
      await load();
    } catch (e) {
      applyApiError(e, fieldTargets, "Upload failed.");
    } finally {
      setSubmitting(false);
    }
  }

  if (error && !pdf) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!pdf) {
    return <LoadingState label="Loading assignment…" />;
  }

  const submission = asSubmissionDetail(pdf.submission_detail);
  const versions: SubmissionVersion[] = submission?.versions ?? [];
  const timeZone = pdf.time_zone ?? null;
  const availability = pdfSubmissionAvailability(pdf, now);

  return (
    <div className="space-y-6">
      <div>
        <div className="flex items-center gap-2">
          <h1 className="mt-1 text-2xl font-bold">{pdf.name}</h1>
          <HelpLink slug="pdf-assignments-learner" />
        </div>
        <p className="mt-1 text-sm text-slate-600">
          {formatPoints(pdf.points_possible)}
          {pdf.effective_open_at
            ? ` · Opens ${formatDateTimeInTimeZone(pdf.effective_open_at, timeZone)}`
            : ""}
          {pdf.effective_due_at
            ? ` · Due ${formatDateTimeInTimeZone(pdf.effective_due_at, timeZone)}` +
              (pdf.allow_late_submissions ? " (late accepted)" : "")
            : ""}
        </p>
      </div>

      {pdf.description.trim() ? (
        <div className="max-w-3xl rounded-lg border border-slate-200 bg-white px-4 py-3 text-sm">
          <AnnotationMarkdown text={pdf.description} />
        </div>
      ) : null}

      {pdf.submission_format === "fixed" ? (
        <section
          aria-labelledby="pdf-template-heading"
          className="rounded-lg border border-slate-200 bg-white px-4 py-3 text-sm"
        >
          <h2 id="pdf-template-heading" className="font-semibold">
            Fixed-length assignment
          </h2>
          {pdf.template_available ? (
            <p className="mt-1 text-slate-600">
              Download the{" "}
              <InlineLink
                href={learnerPdfTemplateFileUrl(courseId, pid)}
                className="font-medium"
              >
                blank template PDF
              </InlineLink>
              , fill in your answers in the marked areas, and upload the
              completed PDF. Your upload must have exactly{" "}
              {pdf.template_page_count ?? "the template's"} page
              {pdf.template_page_count === 1 ? "" : "s"} and the same page sizes
              as the template.
            </p>
          ) : (
            <p className="mt-1 text-amber-700">
              Your instructor has not uploaded the template yet — uploads
              will be rejected until it is configured.
            </p>
          )}
        </section>
      ) : null}

      <section
        aria-labelledby="pdf-submit-heading"
        className="rounded-lg border border-slate-200 bg-white p-6"
      >
        <h2 id="pdf-submit-heading" className="text-lg font-semibold">
          Submit your work
        </h2>
        {availability.canSubmit && !observer ? (
          <>
            <p className="mt-1 text-sm text-slate-600">
              Upload a single PDF. Choosing a file does not upload it — use Upload
              PDF to save it as your latest submission.
              {pdf.submission_format === "fixed"
                ? " It must match the template exactly — same page count and page sizes. "
                : " "}
              You can resubmit as often as you like until the
              deadline — the newest upload is the one that gets graded, and every
              attempt is kept in your history.
            </p>
            <p className="mt-2 text-sm text-slate-600">
              PDF limits: up to {formatFileSizeLimit(pdf.max_file_bytes)} and{" "}
              {pdf.max_file_pages.toLocaleString()} pages.
            </p>
            <form onSubmit={(e) => void handleSubmit(e)} className="mt-4 space-y-3">
              <FieldErrorSummary errors={fieldErrors} targets={fieldTargets} />
              <FormError message={formError} className="text-sm text-red-700" />
              <FilePicker
                accept=".pdf,application/pdf"
                ariaLabel="Choose PDF file"
                label="Choose PDF"
                disabled={submitting}
                fileName={fileName}
                onChange={(files) => {
                  const nextFile = files[0] ?? null;
                  setFile(nextFile);
                  setFileName(nextFile?.name ?? "");
                  clearFieldError("file");
                  if (nextFile && nextFile.size > pdf.max_file_bytes) {
                    setLocalFieldError(
                      "file",
                      `This file is ${formatFileSizeLimit(nextFile.size)}; the maximum is ${formatFileSizeLimit(pdf.max_file_bytes)}. Choose a smaller PDF.`,
                    );
                  }
                }}
                ariaDescribedby={fieldErrors.file ? "pdf-submission-file-error" : undefined}
                ariaInvalid={Boolean(fieldErrors.file)}
              />
              <FieldErrors id="pdf-submission-file" messages={fieldErrors.file} />
              <Button
                variant="primary"
                size="lg"
                type="submit"
                disabled={submitting || !file || file.size > pdf.max_file_bytes}
              >
                {submitting ? "Uploading…" : "Upload PDF"}
              </Button>
              {/* Persistently mounted live region: text updates in place so
                  screen readers reliably announce the completion. */}
              <StatusText tone="polite" className="text-sm font-medium text-emerald-700 empty:m-0">
                {uploadNotice ?? ""}
              </StatusText>
            </form>
          </>
        ) : (
          <p className="mt-1 text-sm text-slate-600">
            {observer ? "Observer mode is read-only — uploads are unavailable." : availability.reason ?? "Uploads are currently closed."}
          </p>
        )}
      </section>

      <LearnerPdfGroupSection
        courseId={courseId}
        pdfId={pid}
        enabled={pdf.group_submissions}
        onChanged={() => void load()}
      />

      {versions.length > 0 && pdf.submission_format !== "fixed" ? (
        <LearnerPdfSelectionsSection
          key={versions[0]?.id ?? "none"}
          courseId={courseId}
          pdfId={pid}
          pageCount={versions[0]?.page_count ?? null}
          fileId={versions[0]?.files[0]?.id ?? null}
        />
      ) : null}

      {activeFileId !== null ? (
        <section aria-label="Text transcript of your submission">
          <PageTextTranscript
            doc={pageTextDoc}
            error={pageTextError}
            headingLevel="h2"
          />
        </section>
      ) : null}

      <section aria-labelledby="pdf-attempts-heading">
        <h2 id="pdf-attempts-heading" className="text-lg font-semibold">
          Your attempts
        </h2>
        {versions.length === 0 ? (
          <div className="mt-3">
            <EmptyState
              title="No submissions yet"
              description="Your uploaded PDFs and their history will appear here."
            />
          </div>
        ) : (
          <ol className="mt-3 space-y-2">
            {versions.map((v) => (
              <li
                key={v.id}
                className="rounded-lg border border-slate-200 bg-white px-4 py-3 text-sm"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-medium">
                    Attempt {v.attempt}
                    {v.id === versions[0]?.id && submission?.state !== "excluded" ? (
                      <span className="ml-2 rounded bg-emerald-100 px-1.5 py-0.5 text-xs font-medium text-emerald-800">
                        Selected for grade
                      </span>
                    ) : null}
                    {v.submitted_on_behalf ? (
                      <span className="ml-2 rounded bg-sky-100 px-1.5 py-0.5 text-xs font-medium text-sky-800">
                        Submitted by course staff
                      </span>
                    ) : submission?.subject?.kind === "group" && v.submitted_by_name ? (
                      <span className="ml-2 text-xs font-normal text-slate-600">
                        group submission by {v.submitted_by_name}
                      </span>
                    ) : null}
                  </span>
                  <span className="text-xs text-slate-600">
                    {v.submitted_at
                      ? formatDateTimeInTimeZone(v.submitted_at, timeZone)
                      : "—"}
                    {v.page_count !== null ? ` · ${v.page_count} pages` : ""}
                  </span>
                </div>
                <ul className="mt-1 space-y-0.5">
                  {v.files.map((f) => (
                    <li key={f.id}>
                      <NewTabLink
                        href={learnerPdfSubmissionFileUrl(courseId, pid, f.id)}
                                              >
                        {f.filename}
                      </NewTabLink>
                      <span className="ml-2 text-xs text-slate-600">
                        {(f.size_bytes / 1024).toFixed(1)} KB
                      </span>
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ol>
        )}
      </section>

      {pdf.grade_released ? (
        <LearnerPdfGradesSection courseId={courseId} pdfId={pid} />
      ) : null}
    </div>
  );
}
