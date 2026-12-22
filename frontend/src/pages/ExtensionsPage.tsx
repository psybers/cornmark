import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useParams } from "react-router";

import {
  ApiError,
  createPdfAssignmentExtension,
  createProjectExtension,
  createQuizExtension,
  deletePdfAssignmentExtension,
  deleteProjectExtension,
  deleteQuizExtension,
  getCourse,
  listAllRoster,
  listCodeProjects,
  listPdfAssignmentExtensions,
  listPdfAssignments,
  listProjectExtensions,
  listQuizExtensions,
  listQuizzes,
  updatePdfAssignmentExtension,
  updateProjectExtension,
  updateQuizExtension,
  type CodeProjectListItem,
  type PdfAssignmentExtension,
  type PdfAssignmentListItem,
  type ProjectExtension,
  type ProjectExtensionCreateBody,
  type ProjectExtensionUpdateBody,
  type QuizExtension,
  type QuizListItem,
  type RosterEnrollment,
} from "../api/client";
import { InlineRouterLink } from "../components/InlineLink";
import { PageHeader, PageState } from "../components/PageHeader";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorTargets,
} from "../components/formErrors";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone, formatInTimeZone, parseInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { ModalDialog } from "../components/ModalDialog";
import { formatAttempts } from "../lib/points";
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

function grantSummary(extension: ProjectExtension, timeZone: string | null): string {
  const parts: string[] = [];
  if (extension.extra_attempts !== null) {
    parts.push(`+${formatAttempts(extension.extra_attempts)}`);
  }
  if (extension.extended_due_at !== null) {
    parts.push(`due ${formatDateTimeInTimeZone(extension.extended_due_at, timeZone)}`);
  }
  return parts.join(" · ") || "—";
}

function targetSummary(extension: {
  target: { type: string; name: string; members: { name: string }[] };
}): string {
  if (extension.target.type === "student") {
    return extension.target.name;
  }
  const members = extension.target.members.map((m) => m.name).join(", ");
  return members ? `${extension.target.name} — ${members}` : extension.target.name;
}

function parsePositiveInteger(value: string): number | null {
  const trimmed = value.trim();
  if (trimmed === "") return null;
  const parsed = Number(trimmed);
  return Number.isInteger(parsed) && parsed >= 1 ? parsed : null;
}


function dueGrantSummary(row: DueExtensionRow, timeZone: string | null): string {
  const parts: string[] = [];
  if (row.kind === "quiz" && row.extraTimeMinutes !== null) {
    parts.push(`${row.extraTimeMinutes} min extra time`);
  }
  if (row.extendedDueAt !== null) {
    parts.push(`due ${formatDateTimeInTimeZone(row.extendedDueAt, timeZone)}`);
  }
  return parts.join(" · ") || "—";
}

// --- Normalized assignment/quiz extension rows ---------------------------

type DueExtensionKind = "pdf" | "quiz";

interface DueExtensionRow {
  kind: DueExtensionKind;
  id: number;
  assignmentId: number;
  assignmentName: string;
  target: { type: string; name: string; members: { name: string }[] };
  extendedDueAt: string | null;
  extraTimeMinutes: number | null;
  effectiveDueAt: string | null;
  createdByEmail: string | null;
  createdAt: string;
}

function toDueRows(
  kind: DueExtensionKind,
  items: (PdfAssignmentExtension | QuizExtension)[],
): DueExtensionRow[] {
  return items.map((ext) => {
    const isPdf = kind === "pdf";
    const pdfExt = ext as PdfAssignmentExtension;
    const quizExt = ext as QuizExtension;
    const rawMembers = ext.target.members as { name?: unknown }[];
    return {
      kind,
      id: ext.id,
      assignmentId: isPdf ? pdfExt.pdf_assignment_id : quizExt.quiz_id,
      assignmentName: isPdf ? pdfExt.pdf_assignment_name : quizExt.quiz_name,
      target: {
        type: String(ext.target.type),
        name: ext.target.name,
        members: rawMembers.map((m) => ({ name: String(m?.name ?? "") })),
      },
      extendedDueAt: ext.extended_due_at,
      extraTimeMinutes: isPdf ? null : quizExt.extra_time_minutes,
      effectiveDueAt: ext.effective_due_at,
      createdByEmail: ext.created_by_email,
      createdAt: ext.created_at,
    };
  });
}

const DUE_KIND_CONFIG: Record<
  DueExtensionKind,
  { noun: string; sectionTitle: string; linkBase: string; emptyHint: string }
> = {
  pdf: {
    noun: "assignment",
    sectionTitle: "Assignments",
    linkBase: "assignments",
    emptyHint: "Create an extension to give a student or group a later PDF deadline.",
  },
  quiz: {
    noun: "quiz",
    sectionTitle: "Quizzes",
    linkBase: "quizzes",
    emptyHint:
      "Create an extension to give a student a later quiz deadline and/or extra timed-attempt minutes.",
  },
};

export function ExtensionsPage() {
  usePageTitle("Extensions");
  const { courseId } = useParams<{ courseId: string }>();
  const [canManageExtensions, setCanManageExtensions] = useState(false);
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const [extensions, setExtensions] = useState<ProjectExtension[] | null>(null);
  const [pdfExtensions, setPdfExtensions] = useState<PdfAssignmentExtension[]>([]);
  const [quizExtensions, setQuizExtensions] = useState<QuizExtension[]>([]);
  const [projects, setProjects] = useState<CodeProjectListItem[]>([]);
  const [pdfAssignments, setPdfAssignments] = useState<PdfAssignmentListItem[]>([]);
  const [quizzes, setQuizzes] = useState<QuizListItem[]>([]);
  const [roster, setRoster] = useState<RosterEnrollment[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [showPdfCreate, setShowPdfCreate] = useState(false);
  const [showQuizCreate, setShowQuizCreate] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [pdfEditingId, setPdfEditingId] = useState<number | null>(null);
  const [quizEditingId, setQuizEditingId] = useState<number | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      const [course, ext, pext, qext, p, pa, q, r] = await Promise.all([
        getCourse(courseId),
        listProjectExtensions(courseId),
        listPdfAssignmentExtensions(courseId),
        listQuizExtensions(courseId),
        listCodeProjects(courseId),
        listPdfAssignments(courseId),
        listQuizzes(courseId),
        listAllRoster(courseId),
      ]);
      setCanManageExtensions(course.can_manage_extensions);
      setTimeZone(course.lms_time_zone ?? null);
      setExtensions(ext);
      setPdfExtensions(pext);
      setQuizExtensions(qext);
      setProjects(p);
      setPdfAssignments(pa);
      setQuizzes(q);
      setRoster(r);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load extensions."));
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (!courseId) {
    return (
      <PageState title="Extensions">
        <LoadingState label="Loading extensions…" />
      </PageState>
    );
  }

  async function removeProject(extension: ProjectExtension) {
    if (!courseId) return;
    setBusyId(`project-${extension.id}`);
    setActionError(null);
    try {
      await deleteProjectExtension(courseId, extension.id);
      setConfirmDeleteId(null);
      await load();
    } catch (e) {
      setActionError(errorDetail(e, "Failed to delete extension."));
      setConfirmDeleteId(null);
    } finally {
      setBusyId(null);
    }
  }

  async function removeDue(kind: DueExtensionKind, extensionId: number) {
    if (!courseId) return;
    setBusyId(`${kind}-${extensionId}`);
    setActionError(null);
    try {
      if (kind === "pdf") {
        await deletePdfAssignmentExtension(courseId, extensionId);
      } else {
        await deleteQuizExtension(courseId, extensionId);
      }
      setConfirmDeleteId(null);
      await load();
    } catch (e) {
      setActionError(errorDetail(e, "Failed to delete extension."));
      setConfirmDeleteId(null);
    } finally {
      setBusyId(null);
    }
  }

  if (error && !extensions) {
    return (
      <PageState title="Extensions">
        <ErrorState detail={error} onRetry={() => void load()} />
      </PageState>
    );
  }
  if (!extensions) {
    return (
      <PageState title="Extensions">
        <LoadingState label="Loading extensions…" />
      </PageState>
    );
  }

  const pdfAssignmentIds = new Map(pdfAssignments.map((p) => [p.id, p.assignment_id]));
  const pdfRows = toDueRows("pdf", pdfExtensions).map((row) => ({
    ...row,
    assignmentId: pdfAssignmentIds.get(row.assignmentId) ?? row.assignmentId,
  }));
  const quizRows = toDueRows("quiz", quizExtensions);

  return (
    <div className="space-y-8">
      <PageHeader
        title="Extensions"
        description="Grant per-student or per-group accommodations: extra attempts and/or a later deadline on code projects, a later due date on assignments, and extra timed-attempt minutes and/or a later due date on quizzes. For grouped work the extension applies to the whole group; otherwise just that student. Course settings control whether TAs can manage extensions or only view them."
      />

      {actionError ? (
        <InlineError panel>{actionError}</InlineError>
      ) : null}
      {error ? (
        <InlineError>{error}</InlineError>
      ) : null}

      {/* --- assignments + quizzes ----------------------------------- */}
      <DueExtensionSection
        courseId={courseId}
        kind="pdf"
        rows={pdfRows}
        assignments={pdfAssignments.map((p) => ({ id: p.id, name: p.assignment_name }))}
        roster={roster}
        timeZone={timeZone}
        canManageExtensions={canManageExtensions}
        showCreate={showPdfCreate}
        onToggleCreate={() => setShowPdfCreate((v) => !v)}
        editingId={pdfEditingId}
        setEditingId={setPdfEditingId}
        confirmDeleteId={confirmDeleteId}
        setConfirmDeleteId={setConfirmDeleteId}
        busyId={busyId}
        onDelete={(id) => void removeDue("pdf", id)}
        onSaved={load}
      />
      <DueExtensionSection
        courseId={courseId}
        kind="quiz"
        rows={quizRows}
        assignments={quizzes.map((q) => ({ id: q.id, name: q.assignment_name }))}
        roster={roster}
        timeZone={timeZone}
        canManageExtensions={canManageExtensions}
        showCreate={showQuizCreate}
        onToggleCreate={() => setShowQuizCreate((v) => !v)}
        editingId={quizEditingId}
        setEditingId={setQuizEditingId}
        confirmDeleteId={confirmDeleteId}
        setConfirmDeleteId={setConfirmDeleteId}
        busyId={busyId}
        onDelete={(id) => void removeDue("quiz", id)}
        onSaved={load}
      />

      {/* --- Code projects ------------------------------------------------ */}
      <section className="space-y-4" aria-labelledby="ext-projects-heading">
        <div className="flex items-center justify-between gap-3">
          <h2 id="ext-projects-heading" className="text-lg font-semibold">
            Code projects
          </h2>
          {canManageExtensions ? (
            <Button variant="primary" size="lg"
              onClick={() => setShowCreate(true)}
            >
              New project extension
            </Button>
          ) : null}
        </div>

        {showCreate ? (
          <ExtensionForm
            courseId={courseId}
            projects={projects}
            roster={roster}
            timeZone={timeZone}
            onCancel={() => setShowCreate(false)}
            onSaved={async () => {
              setShowCreate(false);
              await load();
            }}
          />
        ) : null}

        {extensions.length === 0 ? (
          <EmptyState
            title="No project extensions yet"
            description={
              canManageExtensions
                ? "Create an extension to grant extra attempts or more time to a student or group."
                : "No code-project extensions have been created for this course."
            }
          />
        ) : (
          <ScrollRegion label="Project extensions table" className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
            <table className="w-full text-left text-sm tabular-nums">
              <thead className="border-b border-slate-200 bg-slate-50">
                <tr>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">
                    Project
                  </th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">
                    Target
                  </th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">
                    Grant
                  </th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">
                    Effective limit / due
                  </th>
                  <th scope="col" className="px-3 py-2 text-left font-semibold">
                    Created
                  </th>
                  {canManageExtensions ? (
                    <th scope="col" className="px-3 py-2 text-left font-semibold">
                      Actions
                    </th>
                  ) : null}
                </tr>
              </thead>
              <tbody>
                {extensions.map((extension) => (
                  <tr key={extension.id} className="border-b border-slate-100 last:border-0">
                    <td className="px-3 py-2">
                      <InlineRouterLink
                        to={`/courses/${courseId}/code-projects/${extension.project_id}`}
                      >
                        {extension.project_name}
                      </InlineRouterLink>
                    </td>
                    <td className="px-3 py-2">{targetSummary(extension)}</td>
                    <td className="px-3 py-2">{grantSummary(extension, timeZone)}</td>
                    <td className="px-3 py-2 text-slate-600">
                      {extension.effective_attempt_limit === null
                        ? "Unlimited"
                        : extension.effective_attempt_limit}{" "}
                      /{" "}
                      {extension.effective_due_at
                        ? formatDateTimeInTimeZone(extension.effective_due_at, timeZone)
                        : "—"}
                    </td>
                    <td className="px-3 py-2 text-slate-600">
                      {extension.created_by_email ?? "—"}
                      <span className="block text-xs text-slate-600">
                        {formatDateTimeInTimeZone(extension.created_at, timeZone)}
                      </span>
                    </td>
                    {canManageExtensions ? (
                      <td className="px-3 py-2">
                        {editingId === extension.id ? (
                          <ExtensionEditForm
                            courseId={courseId}
                            extension={extension}
                            timeZone={timeZone}
                            onCancel={() => setEditingId(null)}
                            onSaved={async () => {
                              setEditingId(null);
                              await load();
                            }}
                          />
                        ) : confirmDeleteId === `project-${extension.id}` ? (
                          <span className="flex items-center gap-2">
                            <span className="text-xs text-red-700">Delete?</span>
                            <button
                              type="button"
                              disabled={busyId === `project-${extension.id}`}
                              onClick={() => void removeProject(extension)}
                              className="text-xs font-medium text-red-700 hover:underline disabled:opacity-50"
                            >
                              Confirm
                            </button>
                            <button
                              type="button"
                              onClick={() => setConfirmDeleteId(null)}
                              className="text-xs text-slate-600 hover:underline"
                            >
                              Keep
                            </button>
                          </span>
                        ) : (
                          <span className="flex items-center gap-3">
                            <button
                              type="button"
                              onClick={() => {
                                setEditingId(extension.id);
                                setConfirmDeleteId(null);
                              }}
                              className="text-xs text-sky-700 hover:underline"
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                setConfirmDeleteId(`project-${extension.id}`);
                                setEditingId(null);
                              }}
                              className="text-xs text-red-700 hover:underline"
                            >
                              Delete
                            </button>
                          </span>
                        )}
                      </td>
                    ) : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollRegion>
        )}
      </section>
    </div>
  );
}

interface DueExtensionSectionProps {
  courseId: string;
  kind: DueExtensionKind;
  rows: DueExtensionRow[];
  assignments: { id: number; name: string }[];
  roster: RosterEnrollment[];
  timeZone: string | null;
  canManageExtensions: boolean;
  showCreate: boolean;
  onToggleCreate: () => void;
  editingId: number | null;
  setEditingId: (id: number | null) => void;
  confirmDeleteId: string | null;
  setConfirmDeleteId: (id: string | null) => void;
  busyId: string | null;
  onDelete: (id: number) => void;
  onSaved: () => Promise<void>;
}

function DueExtensionSection({
  courseId,
  kind,
  rows,
  assignments,
  roster,
  timeZone,
  canManageExtensions,
  showCreate,
  onToggleCreate,
  editingId,
  setEditingId,
  confirmDeleteId,
  setConfirmDeleteId,
  busyId,
  onDelete,
  onSaved,
}: DueExtensionSectionProps) {
  const config = DUE_KIND_CONFIG[kind];
  const deleteKey = (id: number) => `${kind}-${id}`;
  return (
    <section className="space-y-4" aria-labelledby={`ext-${kind}-heading`}>
      <div className="flex items-center justify-between gap-3">
        <h2 id={`ext-${kind}-heading`} className="text-lg font-semibold">
          {config.sectionTitle}
        </h2>
        {canManageExtensions ? (
          <Button
            variant="primary"
            size="lg"
            type="button"
            onClick={onToggleCreate}
          >
            New {config.noun} extension
          </Button>
        ) : null}
      </div>

      {showCreate ? (
        <DueExtensionForm
          courseId={courseId}
          kind={kind}
          assignments={assignments}
          roster={roster}
          timeZone={timeZone}
          onCancel={onToggleCreate}
          onSaved={async () => {
            onToggleCreate();
            await onSaved();
          }}
        />
      ) : null}

      {rows.length === 0 ? (
        <EmptyState
          title={`No ${config.sectionTitle.toLowerCase()} extensions yet`}
          description={
            canManageExtensions
              ? config.emptyHint
              : `No ${config.sectionTitle.toLowerCase()} extensions have been created for this course.`
          }
        />
      ) : (
        <ScrollRegion label={`${config.sectionTitle} extensions table`} className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="border-b border-slate-200 bg-slate-50">
              <tr>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  {config.noun === "quiz" ? "Quiz" : "Assignment"}
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Target
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Grant
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Effective due
                </th>
                <th scope="col" className="px-3 py-2 text-left font-semibold">
                  Created
                </th>
                {canManageExtensions ? (
                  <th scope="col" className="px-3 py-2 text-left font-semibold">
                    Actions
                  </th>
                ) : null}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id} className="border-b border-slate-100 last:border-0">
                  <td className="px-3 py-2">
                    <InlineRouterLink
                      to={`/courses/${courseId}/${config.linkBase}/${row.assignmentId}`}
                    >
                      {row.assignmentName}
                    </InlineRouterLink>
                  </td>
                  <td className="px-3 py-2">{targetSummary(row)}</td>
                  <td className="px-3 py-2">
                    {dueGrantSummary(row, timeZone)}
                  </td>
                  <td className="px-3 py-2 text-slate-600">
                    {row.effectiveDueAt
                      ? formatDateTimeInTimeZone(row.effectiveDueAt, timeZone)
                      : "—"}
                  </td>
                  <td className="px-3 py-2 text-slate-600">
                    {row.createdByEmail ?? "—"}
                    <span className="block text-xs text-slate-600">
                      {formatDateTimeInTimeZone(row.createdAt, timeZone)}
                    </span>
                  </td>
                  {canManageExtensions ? (
                    <td className="px-3 py-2">
                      {editingId === row.id ? (
                        <DueExtensionEditForm
                          courseId={courseId}
                          kind={kind}
                          extensionId={row.id}
                          extendedDueAt={row.extendedDueAt}
                          extraTimeMinutes={row.extraTimeMinutes}
                          timeZone={timeZone}
                          onCancel={() => setEditingId(null)}
                          onSaved={async () => {
                            setEditingId(null);
                            await onSaved();
                          }}
                        />
                      ) : confirmDeleteId === deleteKey(row.id) ? (
                        <span className="flex items-center gap-2">
                          <span className="text-xs text-red-700">Delete?</span>
                          <button
                            type="button"
                            disabled={busyId === deleteKey(row.id)}
                            onClick={() => onDelete(row.id)}
                            className="text-xs font-medium text-red-700 hover:underline disabled:opacity-50"
                          >
                            Confirm
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteId(null)}
                            className="text-xs text-slate-600 hover:underline"
                          >
                            Keep
                          </button>
                        </span>
                      ) : (
                        <span className="flex items-center gap-3">
                          <button
                            type="button"
                            onClick={() => {
                              setEditingId(row.id);
                              setConfirmDeleteId(null);
                            }}
                            className="text-xs text-sky-700 hover:underline"
                          >
                            Edit
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setConfirmDeleteId(deleteKey(row.id));
                              setEditingId(null);
                            }}
                            className="text-xs text-red-700 hover:underline"
                          >
                            Delete
                          </button>
                        </span>
                      )}
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </ScrollRegion>
      )}
    </section>
  );
}

interface DueExtensionFormProps {
  courseId: string;
  kind: DueExtensionKind;
  assignments: { id: number; name: string }[];
  roster: RosterEnrollment[];
  timeZone: string | null;
  onCancel: () => void;
  onSaved: () => Promise<void>;
}

function DueExtensionForm({
  courseId,
  kind,
  assignments,
  roster,
  timeZone,
  onCancel,
  onSaved,
}: DueExtensionFormProps) {
  const config = DUE_KIND_CONFIG[kind];
  const [assignmentId, setAssignmentId] = useState("");
  const [studentId, setStudentId] = useState("");
  const [extraTimeMinutes, setExtraTimeMinutes] = useState("");
  const [extendedDueAt, setExtendedDueAt] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const {
    fieldErrors,
    formError,
    setFormError,
    setLocalFieldError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Failed to create extension.");
  const fieldTargets: FieldErrorTargets = {
    ...(kind === "pdf"
      ? { pdf_assignment_id: { id: `due-ext-${kind}-assignment`, label: "Assignment" } }
      : {
          quiz_id: { id: `due-ext-${kind}-assignment`, label: "Quiz" },
          extra_time_minutes: { id: `due-ext-${kind}-extra-time`, label: "Extra time" },
        }),
    target_id: { id: `due-ext-${kind}-student`, label: "Student" },
    extended_due_at: { id: `due-ext-${kind}-due`, label: "Extended due date/time" },
  };

  const studentOptions = roster.filter((r) => r.state === "active");
  const grantInstructionsId = `due-ext-${kind}-grant-help`;
  const extraMinutes = kind === "quiz" ? parsePositiveInteger(extraTimeMinutes) : null;
  const extraInvalid =
    kind === "quiz" && extraTimeMinutes.trim() !== "" && extraMinutes === null;
  const hasGrant =
    kind === "pdf" ? extendedDueAt !== "" : extraMinutes !== null || extendedDueAt !== "";

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    clearErrors();
    if (!studentId) {
      setLocalFieldError("target_id", "Choose a student.");
      return;
    }
    if (extraInvalid) {
      setLocalFieldError("extra_time_minutes", "Enter a positive whole number of minutes.");
      return;
    }
    if (!hasGrant) {
      setFormError("Provide extra time, an extended due date, or both.");
      return;
    }
    const dueAt = parseInTimeZone(extendedDueAt, timeZone);
    if (extendedDueAt !== "" && dueAt === null) {
      setLocalFieldError("extended_due_at", "Enter a valid extended due date.");
      return;
    }
    if (kind === "pdf" && (extendedDueAt === "" || dueAt === null)) {
      setLocalFieldError("extended_due_at", "Enter a valid extended due date.");
      return;
    }
    setSubmitting(true);
    clearErrors();
    try {
      if (kind === "pdf") {
        await createPdfAssignmentExtension(courseId, {
          pdf_assignment_id: Number(assignmentId),
          target_type: "learner",
          target_id: Number(studentId),
          extended_due_at: dueAt as string,
        });
      } else {
        await createQuizExtension(courseId, {
          quiz_id: Number(assignmentId),
          target_type: "learner",
          target_id: Number(studentId),
          extra_time_minutes: extraMinutes,
          extended_due_at: dueAt,
        });
      }
      await onSaved();
    } catch (e) {
      applyApiError(e, fieldTargets, "Failed to create extension.");
      setSubmitting(false);
    }
  }

  return (
    <ModalDialog
      ariaLabelledBy={`due-ext-${kind}-create-title`}
      className="w-full max-w-3xl"
      onClose={onCancel}
    >
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="space-y-4"
      >
        <h2 id={`due-ext-${kind}-create-title`} className="text-lg font-semibold">New {config.noun} extension</h2>
        <FieldErrorSummary errors={fieldErrors} targets={fieldTargets} />
        <FormError message={formError} className="text-sm text-red-700" />
        {kind === "quiz" ? (
          <p id={grantInstructionsId} className="text-sm text-slate-600">
            Provide extra time, an extended due date, or both.
          </p>
        ) : null}
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor={`due-ext-${kind}-assignment`} className="block text-sm font-medium">
              {config.noun === "quiz" ? "Quiz" : "Assignment"}
            </label>
            <select
              id={`due-ext-${kind}-assignment`}
              required
              value={assignmentId}
              onChange={(e) => {
                setAssignmentId(e.target.value);
                setStudentId("");
                clearFieldError(kind === "pdf" ? "pdf_assignment_id" : "quiz_id");
              }}
              {...fieldErrorProps(
                `due-ext-${kind}-assignment`,
                kind === "pdf" ? fieldErrors.pdf_assignment_id : fieldErrors.quiz_id,
              )}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            >
              <option value="">Select…</option>
              {assignments.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
            <FieldErrors
              id={`due-ext-${kind}-assignment`}
              messages={kind === "pdf" ? fieldErrors.pdf_assignment_id : fieldErrors.quiz_id}
            />
          </div>
          <div>
            <label htmlFor={`due-ext-${kind}-student`} className="block text-sm font-medium">
              Student
            </label>
            <select
              id={`due-ext-${kind}-student`}
              required
              value={studentId}
              onChange={(e) => {
                setStudentId(e.target.value);
                clearFieldError("target_id");
              }}
              {...fieldErrorProps(`due-ext-${kind}-student`, fieldErrors.target_id)}
              disabled={!assignmentId}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            >
              <option value="">Select a student…</option>
              {studentOptions.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.student_name}
                </option>
              ))}
            </select>
            <FieldErrors id={`due-ext-${kind}-student`} messages={fieldErrors.target_id} />
            {kind === "pdf" ? (
              <p className="mt-1 text-xs text-slate-600">
                If this student belongs to a submission group, the extension applies to the
                whole group; otherwise it applies to just this student.
              </p>
            ) : null}
          </div>
          {kind === "quiz" ? (
            <div>
              <label htmlFor={`due-ext-${kind}-extra-time`} className="block text-sm font-medium">
                Extra time in minutes (optional)
              </label>
              <input
                id={`due-ext-${kind}-extra-time`}
                type="number"
                min={1}
                step={1}
                value={extraTimeMinutes}
                onChange={(e) => {
                  setExtraTimeMinutes(e.target.value);
                  clearFieldError("extra_time_minutes");
                }}
                {...fieldErrorProps(
                  `due-ext-${kind}-extra-time`,
                  fieldErrors.extra_time_minutes,
                  grantInstructionsId,
                )}
                placeholder="None"
                className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
              />
              <FieldErrors
                id={`due-ext-${kind}-extra-time`}
                messages={fieldErrors.extra_time_minutes}
              />
              <p className="mt-1 text-xs text-slate-600">
                Total additional timed-attempt minutes for this student. Increasing it after
                submission re-opens the attempt.
              </p>
            </div>
          ) : null}
          <div>
            <label htmlFor={`due-ext-${kind}-due`} className="block text-sm font-medium">
              Extended due date/time{kind === "quiz" ? " (optional)" : ""}
            </label>
            <input
              id={`due-ext-${kind}-due`}
              type="datetime-local"
              required={kind === "pdf"}
              value={extendedDueAt}
              onChange={(e) => {
                setExtendedDueAt(e.target.value);
                clearFieldError("extended_due_at");
              }}
              {...fieldErrorProps(
                `due-ext-${kind}-due`,
                fieldErrors.extended_due_at,
                kind === "quiz" ? grantInstructionsId : undefined,
              )}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id={`due-ext-${kind}-due`} messages={fieldErrors.extended_due_at} />
            <p className="mt-1 text-xs text-slate-600">
              Absolute deadline for this student{kind === "pdf" ? "/group" : ""}; must be
              later than the {config.noun} due date.
            </p>
          </div>
        </div>
        <div className="flex gap-2">
          <Button
            variant="primary"
            size="lg"
            type="submit"
            disabled={
              submitting ||
              !assignmentId ||
              !studentId ||
              (kind === "pdf" && !extendedDueAt)
            }
          >
            {submitting ? "Saving…" : "Create extension"}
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

interface DueExtensionEditFormProps {
  courseId: string;
  kind: DueExtensionKind;
  extensionId: number;
  extendedDueAt: string | null;
  extraTimeMinutes: number | null;
  timeZone: string | null;
  onCancel: () => void;
  onSaved: () => Promise<void>;
}

function DueExtensionEditForm({
  courseId,
  kind,
  extensionId,
  extendedDueAt,
  extraTimeMinutes,
  timeZone,
  onCancel,
  onSaved,
}: DueExtensionEditFormProps) {
  const [dueAt, setDueAt] = useState(
    extendedDueAt ? formatInTimeZone(extendedDueAt, timeZone) : "",
  );
  const [extraMinutesValue, setExtraMinutesValue] = useState(
    extraTimeMinutes === null ? "" : String(extraTimeMinutes),
  );
  const [submitting, setSubmitting] = useState(false);
  const editInputId = `due-ext-edit-${kind}-${extensionId}`;
  const extraInputId = `due-ext-edit-extra-${kind}-${extensionId}`;
  const grantInstructionsId = `due-ext-edit-grant-help-${kind}-${extensionId}`;
  const fieldTargets: FieldErrorTargets = {
    extended_due_at: { id: editInputId, label: "Extended due date" },
    extra_time_minutes: { id: extraInputId, label: "Extra time" },
  };
  const {
    fieldErrors,
    formError,
    setFormError,
    setLocalFieldError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Failed to update extension.");

  const extraMinutes = kind === "quiz" ? parsePositiveInteger(extraMinutesValue) : null;
  const extraInvalid =
    kind === "quiz" && extraMinutesValue.trim() !== "" && extraMinutes === null;
  const hasGrant =
    kind === "pdf" ? dueAt !== "" : extraMinutes !== null || dueAt !== "";

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    clearErrors();
    if (extraInvalid) {
      setLocalFieldError("extra_time_minutes", "Enter a positive whole number of minutes.");
      return;
    }
    if (!hasGrant) {
      setFormError("Provide extra time, an extended due date, or both.");
      return;
    }
    const parsed = parseInTimeZone(dueAt, timeZone);
    if (dueAt !== "" && parsed === null) {
      setLocalFieldError("extended_due_at", "Enter a valid extended due date.");
      return;
    }
    if (kind === "pdf" && parsed === null) {
      setLocalFieldError("extended_due_at", "Enter a valid extended due date.");
      return;
    }
    setSubmitting(true);
    clearErrors();
    try {
      if (kind === "pdf") {
        await updatePdfAssignmentExtension(courseId, extensionId, {
          extended_due_at: parsed as string,
        });
      } else {
        await updateQuizExtension(courseId, extensionId, {
          extra_time_minutes: extraMinutes,
          extended_due_at: parsed,
        });
      }
      await onSaved();
    } catch (e) {
      applyApiError(e, fieldTargets, "Failed to update extension.");
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={(e) => void handleSubmit(e)} className="mt-2 space-y-2">
      <FieldErrorSummary errors={fieldErrors} targets={fieldTargets} />
      <FormError message={formError} className="text-xs text-red-700" />
      {kind === "quiz" ? (
        <p id={grantInstructionsId} className="text-xs text-slate-600">
          Provide extra time, an extended due date, or both.
        </p>
      ) : null}
      <div className={`grid gap-2 ${kind === "quiz" ? "sm:grid-cols-2" : ""}`}>
        {kind === "quiz" ? (
          <div>
            <label htmlFor={extraInputId} className="block text-xs font-medium text-slate-700">
              Extra time in minutes
            </label>
            <input
              id={extraInputId}
              type="number"
              min={1}
              step={1}
              value={extraMinutesValue}
              onChange={(e) => {
                setExtraMinutesValue(e.target.value);
                clearFieldError("extra_time_minutes");
              }}
              {...fieldErrorProps(extraInputId, fieldErrors.extra_time_minutes, grantInstructionsId)}
              placeholder="None"
              className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 text-xs"
            />
            <FieldErrors id={extraInputId} messages={fieldErrors.extra_time_minutes} />
          </div>
        ) : null}
        <div>
          <label htmlFor={editInputId} className="block text-xs font-medium text-slate-700">
            Extended due date{kind === "quiz" ? " (optional)" : ""}
          </label>
          <input
            id={editInputId}
            type="datetime-local"
            required={kind === "pdf"}
            value={dueAt}
            onChange={(e) => {
              setDueAt(e.target.value);
              clearFieldError("extended_due_at");
            }}
            {...fieldErrorProps(
              editInputId,
              fieldErrors.extended_due_at,
              kind === "quiz" ? grantInstructionsId : undefined,
            )}
            className="mt-0.5 w-full rounded border border-slate-300 px-2 py-1 text-xs"
          />
          <FieldErrors id={editInputId} messages={fieldErrors.extended_due_at} />
        </div>
      </div>
      <div className="flex items-center gap-2">
        <Button
          variant="primary"
          size="xs"
          type="submit"
          disabled={submitting}
        >
          {submitting ? "Saving…" : "Save"}
        </Button>
        <button
          type="button"
          onClick={onCancel}
          className="text-xs text-slate-600 hover:underline"
        >
          Cancel
        </button>
      </div>
    </form>
  );
}

interface ExtensionFormProps {
  courseId: string;
  projects: CodeProjectListItem[];
  roster: RosterEnrollment[];
  timeZone: string | null;
  onCancel: () => void;
  onSaved: () => Promise<void>;
}

function ExtensionForm({
  courseId,
  projects,
  roster,
  timeZone,
  onCancel,
  onSaved,
}: ExtensionFormProps) {
  const [projectId, setProjectId] = useState("");
  const [studentId, setStudentId] = useState("");
  const [extraAttempts, setExtraAttempts] = useState("");
  const [extendedDueAt, setExtendedDueAt] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const fieldTargets: FieldErrorTargets = {
    project_id: { id: "ext-project", label: "Code project" },
    target_id: { id: "ext-student", label: "Student" },
    extra_attempts: { id: "ext-attempts", label: "Extra attempts" },
    extended_due_at: { id: "ext-due-at", label: "Extended due date/time" },
  };
  const {
    fieldErrors,
    formError,
    setFormError,
    setLocalFieldError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Failed to create extension.");

  const attempts = parsePositiveInteger(extraAttempts);
  const attemptsInvalid = extraAttempts.trim() !== "" && attempts === null;
  const hasGrant = attempts !== null || extendedDueAt !== "";
  const studentOptions = roster.filter((r) => r.state === "active");

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    clearErrors();
    if (attemptsInvalid) {
      setLocalFieldError("extra_attempts", "Enter a positive whole number of extra attempts.");
      return;
    }
    if (!studentId) {
      setLocalFieldError("target_id", "Choose a student.");
      return;
    }
    if (!hasGrant) {
      setFormError("Provide extra attempts and/or an extended due date.");
      return;
    }
    const dueAt = parseInTimeZone(extendedDueAt, timeZone);
    if (extendedDueAt !== "" && dueAt === null) {
      setLocalFieldError("extended_due_at", "Enter a valid extended due date.");
      return;
    }
    const body: ProjectExtensionCreateBody = {
      project_id: Number(projectId),
      target_type: "learner",
      target_id: Number(studentId),
      extra_attempts: attempts,
      extended_due_at: dueAt,
    };
    setSubmitting(true);
    clearErrors();
    try {
      await createProjectExtension(courseId, body);
      await onSaved();
    } catch (e) {
      applyApiError(e, fieldTargets, "Failed to create extension.");
      setSubmitting(false);
    }
  }

  return (
    <ModalDialog
      ariaLabelledBy="project-extension-create-title"
      className="w-full max-w-3xl"
      onClose={onCancel}
    >
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="space-y-4"
      >
        <h2 id="project-extension-create-title" className="text-lg font-semibold">New project extension</h2>
        <FieldErrorSummary errors={fieldErrors} targets={fieldTargets} />
        <FormError message={formError} className="text-sm text-red-700" />
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="ext-project" className="block text-sm font-medium">
              Code project
            </label>
            <select
              id="ext-project"
              required
              value={projectId}
              onChange={(e) => {
                setProjectId(e.target.value);
                setStudentId("");
                clearFieldError("project_id");
              }}
              {...fieldErrorProps("ext-project", fieldErrors.project_id)}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            >
              <option value="">Select a project…</option>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.assignment_name}
                </option>
              ))}
            </select>
            <FieldErrors id="ext-project" messages={fieldErrors.project_id} />
          </div>
          <div>
            <label htmlFor="ext-student" className="block text-sm font-medium">
              Student
            </label>
            <select
              id="ext-student"
              required
              value={studentId}
              onChange={(e) => {
                setStudentId(e.target.value);
                clearFieldError("target_id");
              }}
              {...fieldErrorProps("ext-student", fieldErrors.target_id)}
              disabled={!projectId}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            >
              <option value="">Select a student…</option>
              {studentOptions.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.student_name}
                </option>
              ))}
            </select>
            <FieldErrors id="ext-student" messages={fieldErrors.target_id} />
            <p className="mt-1 text-xs text-slate-600">
              If this student belongs to a project group, the extension applies to the whole
              group; otherwise it applies to just this student.
            </p>
          </div>
          <div>
            <label htmlFor="ext-attempts" className="block text-sm font-medium">
              Extra attempts (optional)
            </label>
            <input
              id="ext-attempts"
              type="number"
              min={1}
              step={1}
              value={extraAttempts}
              onChange={(e) => {
                setExtraAttempts(e.target.value);
                clearFieldError("extra_attempts");
              }}
              {...fieldErrorProps("ext-attempts", fieldErrors.extra_attempts)}
              placeholder="None"
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id="ext-attempts" messages={fieldErrors.extra_attempts} />
            <p className="mt-1 text-xs text-slate-600">
              Added to the project attempt limit for this student/group only.
            </p>
          </div>
          <div>
            <label htmlFor="ext-due-at" className="block text-sm font-medium">
              Extended due date/time (optional)
            </label>
            <input
              id="ext-due-at"
              type="datetime-local"
              value={extendedDueAt}
              onChange={(e) => {
                setExtendedDueAt(e.target.value);
                clearFieldError("extended_due_at");
              }}
              {...fieldErrorProps("ext-due-at", fieldErrors.extended_due_at)}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
            />
            <FieldErrors id="ext-due-at" messages={fieldErrors.extended_due_at} />
            <p className="mt-1 text-xs text-slate-600">
              Absolute deadline for this student/group; must be later than the project due date.
            </p>
          </div>
        </div>
        <div className="flex gap-2">
          <Button
            variant="primary"
            size="lg"
            type="submit"
            disabled={submitting || !projectId || !studentId || !hasGrant || attemptsInvalid}
          >
            {submitting ? "Saving…" : "Create extension"}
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

interface ExtensionEditFormProps {
  courseId: string;
  extension: ProjectExtension;
  timeZone: string | null;
  onCancel: () => void;
  onSaved: () => Promise<void>;
}

function ExtensionEditForm({
  courseId,
  extension,
  timeZone,
  onCancel,
  onSaved,
}: ExtensionEditFormProps) {
  const [extraAttempts, setExtraAttempts] = useState(
    extension.extra_attempts === null ? "" : String(extension.extra_attempts),
  );
  const [extendedDueAt, setExtendedDueAt] = useState(
    extension.extended_due_at ? formatInTimeZone(extension.extended_due_at, timeZone) : "",
  );
  const [submitting, setSubmitting] = useState(false);
  const attemptsInputId = `project-ext-edit-attempts-${extension.id}`;
  const dueInputId = `project-ext-edit-due-${extension.id}`;
  const fieldTargets: FieldErrorTargets = {
    extra_attempts: { id: attemptsInputId, label: "Extra attempts" },
    extended_due_at: { id: dueInputId, label: "Extended due date" },
  };
  const {
    fieldErrors,
    formError,
    setFormError,
    setLocalFieldError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Failed to update extension.");

  const attempts = parsePositiveInteger(extraAttempts);
  const attemptsInvalid = extraAttempts.trim() !== "" && attempts === null;
  const hasGrant = attempts !== null || extendedDueAt !== "";

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    clearErrors();
    if (attemptsInvalid) {
      setLocalFieldError("extra_attempts", "Enter a positive whole number of extra attempts.");
      return;
    }
    if (!hasGrant) {
      setFormError("Provide extra attempts and/or an extended due date.");
      return;
    }
    const dueAt = parseInTimeZone(extendedDueAt, timeZone);
    if (extendedDueAt !== "" && dueAt === null) {
      setLocalFieldError("extended_due_at", "Enter a valid extended due date.");
      return;
    }
    const body: ProjectExtensionUpdateBody = {
      extra_attempts: attempts,
      extended_due_at: dueAt,
    };
    setSubmitting(true);
    clearErrors();
    try {
      await updateProjectExtension(courseId, extension.id, body);
      await onSaved();
    } catch (e) {
      applyApiError(e, fieldTargets, "Failed to update extension.");
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={(e) => void handleSubmit(e)} className="mt-2 space-y-2">
      <FieldErrorSummary errors={fieldErrors} targets={fieldTargets} />
      <FormError message={formError} className="text-xs text-red-700" />
      <div className="grid gap-2 sm:grid-cols-2">
        <div>
          <input
            id={attemptsInputId}
            aria-label="Extra attempts"
            type="number"
            min={1}
            step={1}
            value={extraAttempts}
            onChange={(e) => {
              setExtraAttempts(e.target.value);
              clearFieldError("extra_attempts");
            }}
            {...fieldErrorProps(attemptsInputId, fieldErrors.extra_attempts)}
            placeholder="Extra attempts"
            className="rounded border border-slate-300 px-2 py-1 text-xs"
          />
          <FieldErrors id={attemptsInputId} messages={fieldErrors.extra_attempts} />
        </div>
        <div>
          <input
            id={dueInputId}
            aria-label="Extended due date"
            type="datetime-local"
            value={extendedDueAt}
            onChange={(e) => {
              setExtendedDueAt(e.target.value);
              clearFieldError("extended_due_at");
            }}
            {...fieldErrorProps(dueInputId, fieldErrors.extended_due_at)}
            className="rounded border border-slate-300 px-2 py-1 text-xs"
          />
          <FieldErrors id={dueInputId} messages={fieldErrors.extended_due_at} />
        </div>
      </div>
      <div className="flex items-center gap-2">
        <Button
          variant="primary"
          size="xs"
          type="submit"
          disabled={submitting || !hasGrant || attemptsInvalid}
        >
          {submitting ? "Saving…" : "Save"}
        </Button>
        <button
          type="button"
          onClick={onCancel}
          className="text-xs text-slate-600 hover:underline"
        >
          Cancel
        </button>
      </div>
    </form>
  );
}
