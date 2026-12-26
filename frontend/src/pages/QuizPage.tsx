import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router";

import {
  ApiError,
  deleteQuiz,
  getCourse,
  getQuiz,
  publishQuiz,
  unpublishQuiz,
  updateQuiz,
  type Quiz,
} from "../api/client";
import { AnnotationMarkdown } from "../components/AnnotationMarkdown";
import { PublishControls } from "../components/PublishControls";
import { MarkdownField } from "../components/MarkdownField";
import { MaxPointsField } from "../components/MaxPointsField";
import { pointsPossibleValidationError } from "../components/LocalAssignmentFields";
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
import { HelpLink } from "../components/HelpLink";
import { ErrorState, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone, formatInTimeZone, parseInTimeZone } from "../lib/timezone";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { useSavedFeedback } from "../lib/useSavedFeedback";
import { Button } from "../components/Button";
import { formatPoints } from "../lib/points";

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

const STATE_LABELS: Record<string, string> = {
  draft: "Draft",
  published: "Published",
};

export function QuizPage() {
  usePageTitle("Quiz");
  const { courseId: courseIdParam, quizId } = useParams<{
    courseId: string;
    quizId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const qid = Number(quizId ?? "");
  const navigate = useNavigate();

  const [quiz, setQuiz] = useState<Quiz | null>(null);
  const [role, setRole] = useState<string | null>(null);
  const [lmsTimeZone, setLmsTimeZone] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [publishBusy, setPublishBusy] = useState(false);
  const [publishError, setPublishError] = useState<string | null>(null);
  const [confirmingDelete, setConfirmingDelete] = useState(false);

  const load = useCallback(async () => {
    if (!courseId) return;
    if (Number.isNaN(qid)) {
      setError("Quiz not found.");
      return;
    }
    try {
      const [q, c] = await Promise.all([getQuiz(courseId, qid), getCourse(courseId)]);
      setQuiz(q);
      setRole(c.role);
      setLmsTimeZone(c.lms_time_zone ?? null);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load quiz."));
    }
  }, [courseId, qid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function handlePublication(action: "publish" | "unpublish") {
    if (!quiz) return;
    setPublishBusy(true);
    setPublishError(null);
    try {
      const request = action === "publish" ? publishQuiz : unpublishQuiz;
      setQuiz(await request(courseId, quiz.id, quiz.revision));
    } catch (e) {
      setPublishError(errorDetail(e, `Failed to ${action} quiz.`));
    } finally {
      setPublishBusy(false);
    }
  }

  async function handleDelete() {
    if (!quiz) return;
    setBusy(true);
    setError(null);
    try {
      await deleteQuiz(courseId, quiz.id, { expected_revision: quiz.revision });
      void navigate(`/courses/${courseId}/quizzes`);
    } catch (e) {
      setError(errorDetail(e, "Failed to delete quiz."));
      setBusy(false);
      setConfirmingDelete(false);
    }
  }

  if (error && !quiz) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!quiz) {
    return <LoadingState label="Loading quiz…" />;
  }

  const isStaff = role === "instructor" || role === "ta";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-semibold text-slate-900">Settings</h1>
            <HelpLink {...STAFF_HELP.quizSettings} />
            <span className="text-sm text-slate-600">{formatPoints(quiz.points_possible)}</span>
            <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">
              {STATE_LABELS[quiz.state] ?? quiz.state}
            </span>
          </div>
          <p className="mt-1 text-sm text-slate-600">
            Opens{" "}
            {quiz.effective_open_at
              ? formatDateTimeInTimeZone(quiz.effective_open_at, lmsTimeZone)
              : "anytime"}
            {" · Due "}
            {quiz.effective_due_at
              ? formatDateTimeInTimeZone(quiz.effective_due_at, lmsTimeZone)
              : "no deadline"}
            {quiz.open_at || quiz.due_at ? " (overrides set)" : ""}
          </p>
        </div>
        {isStaff ? (
          <PublishControls
            published={quiz.state === "published"}
            publishLabel="Publish quiz"
            publishDescription="Publish this quiz? Learners can open it when the open date arrives, and the outline is locked while published."
            unpublishDescription="Unpublish this quiz? Learners lose access and the outline becomes editable. Unpublishing is blocked once attempts exist."
            busy={publishBusy}
            error={publishError}
            onPublish={() => void handlePublication("publish")}
            onUnpublish={() => void handlePublication("unpublish")}
          />
        ) : null}
      </div>

      {isStaff ? (
        <QuizSettingsForm
          courseId={courseId}
          quiz={quiz}
          timeZone={lmsTimeZone}
          onSaved={setQuiz}
        />
      ) : (
        <AnnotationMarkdown text={quiz.description} />
      )}

      {isStaff && quiz.can_delete ? (
        <section className="rounded-lg border border-red-200 bg-red-50 p-4">
          <h2 className="text-sm font-semibold text-red-800">Danger zone</h2>
          {confirmingDelete ? (
            <div className="mt-2 flex items-center gap-3">
              <span className="text-sm text-red-800">
                Delete this quiz? Its questions and responses are removed.
              </span>
              <Button
                variant="danger"
                size="md"
                type="button"
                disabled={busy}
                onClick={() => void handleDelete()}
              >
                Confirm delete
              </Button>
              <Button variant="subtle" size="sm"
                type="button"
                onClick={() => setConfirmingDelete(false)}
              >
                Keep
              </Button>
            </div>
          ) : (
            <Button variant="secondary" size="md" className="mt-2 border-red-300 text-red-700 hover:bg-red-100"
              onClick={() => setConfirmingDelete(true)}
            >
              Delete quiz
            </Button>
          )}
        </section>
      ) : null}
    </div>
  );
}


const QUIZ_SETTINGS_FIELD_TARGETS = {
  points_possible: { id: "quiz-settings-points-possible", label: "Max points" },
  open_at: { id: "quiz-settings-open", label: "Opens at" },
  due_at: { id: "quiz-settings-due", label: "Due at" },
  description: { id: "quiz-settings-description", label: "Description" },
  time_limit_minutes: { id: "quiz-settings-time-limit", label: "Time limit" },
  paginate_by_group: { id: "quiz-settings-paginate", label: "Paginate by outline group" },
  shuffle_questions: { id: "quiz-settings-shuffle", label: "Shuffle top-level questions" },
  regrade_request_window_days: {
    id: "quiz-regrade-window-days",
    label: "Days after grade release",
  },
  regrade_request_window_unlimited: {
    id: "quiz-regrade-window-mode",
    label: "Regrade request window",
  },
  late_cutoff_at: { id: "quiz-late-late-cutoff", label: "Late submission cutoff" },
  late_penalty: { id: "quiz-late-late-penalty", label: "Late submission penalty" },
} satisfies FieldErrorTargets;

function QuizSettingsForm({
  courseId,
  quiz,
  timeZone,
  onSaved,
}: {
  courseId: string;
  quiz: Quiz;
  timeZone: string | null;
  onSaved: (quiz: Quiz) => void;
}) {
  const [maxPoints, setMaxPoints] = useState(quiz.points_possible);
  const [openAt, setOpenAt] = useState(
    quiz.open_at ? formatInTimeZone(quiz.open_at, timeZone) : "",
  );
  const [dueAt, setDueAt] = useState(
    quiz.due_at ? formatInTimeZone(quiz.due_at, timeZone) : "",
  );
  const [description, setDescription] = useState(quiz.description);
  const [timeLimit, setTimeLimit] = useState(
    quiz.time_limit_minutes ? String(quiz.time_limit_minutes) : "",
  );
  const [paginateByGroup, setPaginateByGroup] = useState(quiz.paginate_by_group);
  const [shuffleQuestions, setShuffleQuestions] = useState(quiz.shuffle_questions);
  const [windowMode, setWindowMode] = useState<RegradeWindowMode>(() =>
    windowModeFromAssessment(
      quiz.regrade_request_window_days,
      quiz.regrade_request_window_unlimited,
    ),
  );
  const [windowDays, setWindowDays] = useState(
    quiz.regrade_request_window_days === null
      ? ""
      : String(quiz.regrade_request_window_days),
  );
  const [late, setLate] = useState<LateSubmissionFormValue>(() =>
    lateFormFromDocument(quiz, timeZone),
  );
  const [busy, setBusy] = useState(false);
  const {
    fieldErrors,
    formError,
    setLocalFieldError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("Failed to save quiz settings.");
  const formValues = [
    maxPoints,
    openAt,
    dueAt,
    description,
    timeLimit,
    paginateByGroup,
    shuffleQuestions,
    windowMode,
    windowDays,
    late,
  ];
  const savedFeedback = useSavedFeedback(formValues);

  // Fields initialize from the loaded document and stay local afterwards:
  // a stale expected_revision returns 409 with input preserved rather than
  // silently discarding edits (PLAN.md §3 conflict rule).
  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    clearErrors();
    const trimmed = timeLimit.trim();
    const parsedLimit = trimmed === "" ? null : Number(trimmed);
    if (parsedLimit !== null && (!Number.isInteger(parsedLimit) || parsedLimit < 1)) {
      setLocalFieldError(
        "time_limit_minutes",
        "Enter a positive whole number of minutes.",
      );
      setBusy(false);
      return;
    }
    if (!quiz.lms_linked) {
      const pointsError = pointsPossibleValidationError(maxPoints);
      if (pointsError) {
        setLocalFieldError("points_possible", pointsError);
        setBusy(false);
        return;
      }
    }
    const windowPayload = assessmentWindowPayload(windowMode, windowDays);
    if (windowPayload === null) {
      setLocalFieldError(
        "regrade_request_window_days",
        "Enter a whole number of days (0 or more).",
      );
      setBusy(false);
      return;
    }
    savedFeedback.reset();
    try {
      const updated = await updateQuiz(courseId, quiz.id, {
        open_at: parseInTimeZone(openAt, timeZone),
        due_at: parseInTimeZone(dueAt, timeZone),
        description,
        time_limit_minutes: parsedLimit,
        paginate_by_group: paginateByGroup,
        shuffle_questions: shuffleQuestions,
        ...windowPayload,
        ...latePayloadFromForm(late, timeZone),
        ...(quiz.lms_linked ? {} : { points_possible: maxPoints.trim() }),
        expected_revision: quiz.revision,
      });
      onSaved(updated);
      savedFeedback.markSaved(formValues);
    } catch (e) {
      applyApiError(e, QUIZ_SETTINGS_FIELD_TARGETS, "Failed to save quiz settings.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      onSubmit={(e) => void handleSubmit(e)}
      className="space-y-4 rounded-lg border border-slate-200 bg-white p-6"
      aria-label="Quiz settings"
    >
      <h2 className="text-lg font-semibold">Settings</h2>
      <FieldErrorSummary errors={fieldErrors} targets={QUIZ_SETTINGS_FIELD_TARGETS} />
      <FormError message={formError} className="text-sm text-red-700" />
      {savedFeedback.saved ? (
        <p role="status" className="text-sm text-green-700">
          Settings saved.
        </p>
      ) : null}
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <MaxPointsField
            id="quiz-settings-points-possible"
            value={maxPoints}
            onChange={(value) => {
              setMaxPoints(value);
              clearFieldError("points_possible");
            }}
            lmsLinked={quiz.lms_linked}
            editable
            errors={fieldErrors.points_possible}
          />
        </div>
        <div>
          <label htmlFor="quiz-settings-open" className={labelClass}>
            Opens at (optional)
          </label>
          <input
            id="quiz-settings-open"
            type="datetime-local"
            value={openAt}
            onChange={(e) => { setOpenAt(e.target.value); clearFieldError("open_at"); }}
            {...fieldErrorProps("quiz-settings-open", fieldErrors.open_at)}
            className={inputClass}
          />
          <FieldErrors id="quiz-settings-open" messages={fieldErrors.open_at} />
        </div>
        <div>
          <label htmlFor="quiz-settings-due" className={labelClass}>
            Due at (optional)
          </label>
          <input
            id="quiz-settings-due"
            type="datetime-local"
            value={dueAt}
            onChange={(e) => { setDueAt(e.target.value); clearFieldError("due_at"); }}
            {...fieldErrorProps("quiz-settings-due", fieldErrors.due_at)}
            className={inputClass}
          />
          <FieldErrors id="quiz-settings-due" messages={fieldErrors.due_at} />
        </div>
        <div>
          <label htmlFor="quiz-settings-time-limit" className={labelClass}>
            Time limit in minutes (optional)
          </label>
          <input
            id="quiz-settings-time-limit"
            type="number"
            min={1}
            step={1}
            value={timeLimit}
            onChange={(e) => { setTimeLimit(e.target.value); clearFieldError("time_limit_minutes"); }}
            {...fieldErrorProps("quiz-settings-time-limit", fieldErrors.time_limit_minutes)}
            className={inputClass}
          />
          <FieldErrors id="quiz-settings-time-limit" messages={fieldErrors.time_limit_minutes} />
          <p className="mt-1 text-xs text-slate-600">
            When set, each attempt auto-submits this many minutes after the
            learner starts the quiz — never past the due date, so a late
            start gets a shorter limit. Leave blank for no time limit.
          </p>
        </div>
        <div className="sm:col-span-2">
          <label htmlFor="quiz-settings-description" className={labelClass}>
            Description (Markdown, shown to students)
          </label>
          <MarkdownField
            id="quiz-settings-description"
            value={description}
            onChange={(v) => { setDescription(v); clearFieldError("description"); }}
            ariaInvalid={Boolean(fieldErrors.description?.length)}
            ariaDescribedby={fieldErrors.description?.length ? "quiz-settings-description-error" : undefined}
            rows={5}
          />
          <FieldErrors id="quiz-settings-description" messages={fieldErrors.description} />
        </div>
        <div className="sm:col-span-2">
          <label className="flex items-start gap-2 text-sm">
            <input
              id="quiz-settings-shuffle"
              type="checkbox"
              checked={shuffleQuestions}
              onChange={(e) => { setShuffleQuestions(e.target.checked); clearFieldError("shuffle_questions"); }}
              {...fieldErrorProps("quiz-settings-shuffle", fieldErrors.shuffle_questions)}
              className="mt-0.5"
            />
            <span>
              <span className="font-medium">Shuffle top-level questions</span>
              <span className="block text-slate-600">
                Give each student a stable shuffled order of top-level
                questions and groups; questions inside a group keep their
                authored order.
              </span>
            </span>
          </label>
          <FieldErrors id="quiz-settings-shuffle" messages={fieldErrors.shuffle_questions} />
        </div>
        <div className="sm:col-span-2">
          <label className="flex items-start gap-2 text-sm">
            <input
              id="quiz-settings-paginate"
              type="checkbox"
              checked={paginateByGroup}
              onChange={(e) => { setPaginateByGroup(e.target.checked); clearFieldError("paginate_by_group"); }}
              {...fieldErrorProps("quiz-settings-paginate", fieldErrors.paginate_by_group)}
              className="mt-0.5"
            />
            <span>
              <span className="font-medium">Paginate by outline group</span>
              <span className="block text-slate-600">
                Show each top-level group on its own page while taking the
                quiz; ungrouped questions appear on the preceding group's
                page (leading ungrouped questions get their own page). When
                off, every question appears on a single page.
              </span>
            </span>
          </label>
          <FieldErrors id="quiz-settings-paginate" messages={fieldErrors.paginate_by_group} />
        </div>
        <RegradeWindowFields
          idPrefix="quiz-regrade-window"
          mode={windowMode}
          days={windowDays}
          onModeChange={(mode) => {
            setWindowMode(mode);
            clearFieldError("regrade_request_window_unlimited");
          }}
          onDaysChange={(value) => {
            setWindowDays(value);
            clearFieldError("regrade_request_window_days");
          }}
          modeErrors={fieldErrors.regrade_request_window_unlimited}
          daysErrors={fieldErrors.regrade_request_window_days}
        />
        {dueAt || quiz.effective_due_at ? (
          <div className="sm:col-span-2">
            <LateSubmissionSettings
              idPrefix="quiz-late"
              value={late}
              onChange={(next) => {
                setLate(next);
                clearFieldError("late_cutoff_at");
                clearFieldError("late_penalty");
              }}
              cutoffErrors={fieldErrors.late_cutoff_at}
              penaltyErrors={fieldErrors.late_penalty}
            />
          </div>
        ) : null}
      </div>
      <Button
        variant="primary"
        size="lg"
        type="submit"
        disabled={busy}
      >
        {busy ? "Saving…" : "Save settings"}
      </Button>
    </form>
  );
}
