import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";

import {
  ApiError,
  applyQuizQuestionGrade,
  getCourse,
  getQuiz,
  getQuizQuestionGradeGroups,
  getQuizQuestions,
  getQuizRegradeRequest,
  type QuestionsDocument,
  type Quiz,
  type QuizRegradeRequestDetail,
  type QuizAnswerGroup,
  type QuizGroupMember,
  type QuizQuestionGradeGroups,
} from "../api/client";
import { QuizAutoGradedResponse } from "../components/QuizAutoGradedResponse";
import {
  QuizGradeEditor,
  quizGradeSummary,
  type QuizGradeEditorActions,
} from "../components/QuizGradeEditor";
import { QuizStaffCorrectAnswer } from "../components/QuizCorrectAnswer";
import { QuizRegradeResolveControls } from "../components/QuizRegradeResolve";
import { RegradeRequestContext } from "../components/RegradeRequestContext";
import { QuizResponseValue } from "../components/QuizResponseValue";
import { AnnotationMarkdown } from "../components/AnnotationMarkdown";
import {
  GradingShortcutHelpButton,
  GradingShortcutHelpDialog,
  useGradingWorkspaceShortcuts,
} from "../components/GradingWorkspaceShortcuts";
import { HelpLink } from "../components/HelpLink";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { Button } from "../components/Button";
import { InlineRouterLink } from "../components/InlineLink";
import { formatAttempts, formatPoints, formatScoreOutOf } from "../lib/points";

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

const TYPE_LABELS: Record<string, string> = {
  short_answer: "Short answer",
  essay: "Essay",
  numeric: "Numeric",
  true_false: "True/False",
  multiple_choice: "Multiple choice",
  ordering: "Ordering",
  matching: "Matching",
  file_upload: "File upload",
};

export function QuizQuestionGradePage() {
  usePageTitle("Quiz question grading");
  const { courseId: courseIdParam, quizId, questionId } = useParams<{
    courseId: string;
    quizId: string;
    questionId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const qid = Number(quizId ?? "");
  const questionNum = Number(questionId ?? "");
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const regradeRequestParam = searchParams.get("regrade_request");
  const regradeRequestId =
    regradeRequestParam !== null && /^\d+$/.test(regradeRequestParam)
      ? Number(regradeRequestParam)
      : null;
  const attemptParam = searchParams.get("attempt");
  const attemptParamId =
    attemptParam !== null && /^\d+$/.test(attemptParam)
      ? Number(attemptParam)
      : null;

  const [quiz, setQuiz] = useState<Quiz | null>(null);
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const [doc, setDoc] = useState<QuizQuestionGradeGroups | null>(null);
  const [questionsDoc, setQuestionsDoc] = useState<QuestionsDocument | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [regradeRequest, setRegradeRequest] =
    useState<QuizRegradeRequestDetail | null>(null);
  const [regradeRequestError, setRegradeRequestError] = useState<string | null>(
    null,
  );
  const [expandedAttemptId, setExpandedAttemptId] = useState<number | null>(null);
  const [helpOpen, setHelpOpen] = useState(false);
  const dirtyEditors = useRef<Set<number>>(new Set());
  const editorActions = useRef<QuizGradeEditorActions | null>(null);
  const registerEditorActions = useCallback(
    (actions: QuizGradeEditorActions | null) => {
      editorActions.current = actions;
    },
    [],
  );
  const saveOpenEditor = useCallback(() => {
    const save = editorActions.current?.save;
    if (!save) return false;
    save();
    return true;
  }, []);
  const saveOpenEditorAndNext = useCallback(() => {
    const saveAndNext = editorActions.current?.saveAndNext;
    if (!saveAndNext) return false;
    saveAndNext();
    return true;
  }, []);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(qid) || Number.isNaN(questionNum)) return;
    try {
      const [q, groups, questions, course] = await Promise.all([
        getQuiz(courseId, qid),
        getQuizQuestionGradeGroups(courseId, qid, questionNum),
        getQuizQuestions(courseId, qid),
        getCourse(courseId).catch(() => null),
      ]);
      setQuiz(q);
      setTimeZone(course?.lms_time_zone ?? null);
      setDoc(groups);
      setQuestionsDoc(questions);
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load question grading."));
    }
  }, [courseId, qid, questionNum]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const refreshRegradeRequest = useCallback(() => {
    if (
      !courseId ||
      Number.isNaN(qid) ||
      Number.isNaN(questionNum) ||
      regradeRequestId === null ||
      !Number.isSafeInteger(regradeRequestId)
    ) {
      return;
    }
    getQuizRegradeRequest(courseId, qid, regradeRequestId)
      .then((detail) => {
        if (
          detail.id === regradeRequestId &&
          detail.question.id === questionNum &&
          (attemptParamId === null || detail.attempt.id === attemptParamId)
        ) {
          setRegradeRequest(detail);
        }
      })
      .catch(() => undefined);
  }, [courseId, qid, questionNum, regradeRequestId, attemptParamId]);

  useEffect(() => {
    let cancelled = false;
    void Promise.resolve().then(() => {
      if (cancelled) return;
      setRegradeRequest(null);
      setRegradeRequestError(null);
      if (
        !courseId ||
        Number.isNaN(qid) ||
        Number.isNaN(questionNum) ||
        regradeRequestId === null ||
        !Number.isSafeInteger(regradeRequestId)
      ) {
        return;
      }
      getQuizRegradeRequest(courseId, qid, regradeRequestId)
        .then((detail) => {
          if (cancelled) return;
          if (
            detail.id !== regradeRequestId ||
            detail.question.id !== questionNum ||
            (attemptParamId !== null && detail.attempt.id !== attemptParamId)
          ) {
            setRegradeRequestError(
              "This regrade request belongs to a different question or attempt.",
            );
            return;
          }
          setRegradeRequest(detail);
        })
        .catch((e) => {
          if (!cancelled)
            setRegradeRequestError(
              errorDetail(e, "Could not load the regrade request."),
            );
        });
    });
    return () => {
      cancelled = true;
    };
  }, [courseId, qid, questionNum, regradeRequestId, attemptParamId]);

  const members = doc?.groups.flatMap((g) => g.members) ?? [];
  const leafQuestionsForNav = (questionsDoc?.questions ?? []).filter(
    (q) => q.kind === "leaf",
  );
  const questionIndexForNav = doc
    ? leafQuestionsForNav.findIndex((q) => q.id === doc.question.id)
    : -1;
  const prevQuestionForNav =
    questionIndexForNav > 0 ? leafQuestionsForNav[questionIndexForNav - 1] : null;
  const nextQuestionForNav =
    questionIndexForNav >= 0 && questionIndexForNav < leafQuestionsForNav.length - 1
      ? leafQuestionsForNav[questionIndexForNav + 1]
      : null;
  const navQueryForShortcuts = searchParams.toString();
  const gradingHrefForShortcuts = (id: number) =>
    `/courses/${courseId}/quizzes/${qid}/grading/${id}${navQueryForShortcuts ? `?${navQueryForShortcuts}` : ""}`;
  const visibleFocusAttemptId =
    regradeRequest !== null &&
    regradeRequestId !== null &&
    regradeRequest.id === regradeRequestId &&
    doc !== null &&
    regradeRequest.question.id === doc.question.id
      ? regradeRequest.attempt.id
      : null;
  const autoFocusedAttemptRef = useRef<number | null>(null);
  const confirmDiscardIfDirty = () =>
    dirtyEditors.current.size === 0 ||
    window.confirm("Discard unsaved grade edits?");
  const requestExpandAttempt = (attemptId: number | null) => {
    if (dirtyEditors.current.size > 0 && !confirmDiscardIfDirty()) {
      return;
    }
    if (attemptId !== expandedAttemptId) dirtyEditors.current.clear();
    setExpandedAttemptId(attemptId);
  };
  const handleEditorDirty = (attemptId: number, dirty: boolean) => {
    if (dirty) dirtyEditors.current.add(attemptId);
    else dirtyEditors.current.delete(attemptId);
  };
  const navigateToQuestion = (id: number) => {
    if (confirmDiscardIfDirty()) {
      dirtyEditors.current.clear();
      navigate(gradingHrefForShortcuts(id));
    }
  };

  useEffect(() => {
    if (visibleFocusAttemptId === null) {
      autoFocusedAttemptRef.current = null;
      return;
    }
    if (autoFocusedAttemptRef.current === visibleFocusAttemptId) return;
    autoFocusedAttemptRef.current = visibleFocusAttemptId;
    // The disputed attempt must be expanded deterministically when its
    // asynchronous request and grading-group document have both arrived.
    setExpandedAttemptId(visibleFocusAttemptId);
  }, [visibleFocusAttemptId]);

  useEffect(() => {
    if (expandedAttemptId === null) return;
    document
      .getElementById(`quiz-grading-attempt-${expandedAttemptId}`)
      ?.scrollIntoView?.({ block: "nearest" });
  }, [expandedAttemptId]);

  const ungradedAfter = (currentAttemptId: number | null): QuizGroupMember | null => {
    if (members.length === 0) return null;
    const currentIndex =
      currentAttemptId === null
        ? -1
        : members.findIndex((m) => m.attempt_id === currentAttemptId);
    for (let offset = 1; offset <= members.length; offset += 1) {
      const member = members[(currentIndex + offset) % members.length];
      if (member.attempt_id === currentAttemptId) continue;
      if (!member.grade || (member.grade.state !== "graded" && member.grade.state !== "excluded")) {
        return member;
      }
    }
    return null;
  };
  const nextUngradedMember = ungradedAfter(expandedAttemptId);
  const stepMember = (delta: 1 | -1) => {
    if (members.length === 0) return;
    const currentIndex =
      expandedAttemptId === null
        ? -1
        : members.findIndex((m) => m.attempt_id === expandedAttemptId);
    const nextIndex =
      currentIndex === -1
        ? delta === 1
          ? 0
          : members.length - 1
        : currentIndex + delta;
    if (nextIndex < 0 || nextIndex >= members.length) return;
    requestExpandAttempt(members[nextIndex].attempt_id);
  };
  const openHelp = useCallback(() => setHelpOpen(true), []);
  useGradingWorkspaceShortcuts({
    enabled: !helpOpen,
    onPrevious: members.length > 0 ? () => stepMember(-1) : undefined,
    onNext: members.length > 0 ? () => stepMember(1) : undefined,
    onPreviousContext: prevQuestionForNav
      ? () => navigateToQuestion(prevQuestionForNav.id)
      : undefined,
    onNextContext: nextQuestionForNav
      ? () => navigateToQuestion(nextQuestionForNav.id)
      : undefined,
    onNextUngraded: nextUngradedMember
      ? () => requestExpandAttempt(nextUngradedMember.attempt_id)
      : undefined,
    onSave: saveOpenEditor,
    onSaveAndNext: saveOpenEditorAndNext,
    onOpenHelp: openHelp,
  });

  if (error && !doc) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!quiz || !doc || !questionsDoc) {
    return <LoadingState label="Loading question grading…" />;
  }

  const question = doc.question;
  const leafQuestions = leafQuestionsForNav;
  const questionIndex = questionIndexForNav;
  const prevQuestion = prevQuestionForNav;
  const nextQuestion = nextQuestionForNav;
  const navQuery = searchParams.toString();
  const gradingHref = (id: number) =>
    `/courses/${courseId}/quizzes/${quiz.id}/grading/${id}${navQuery ? `?${navQuery}` : ""}`;
  const visibleRegradeRequest =
    regradeRequest !== null &&
    regradeRequestId !== null &&
    regradeRequest.id === regradeRequestId &&
    regradeRequest.question.id === questionNum
      ? regradeRequest
      : null;
  const gradedCount = doc.groups
    .flatMap((g) => g.members)
    .filter((m) => m.grade && (m.grade.state === "graded" || m.grade.state === "excluded"))
    .length;
  const totalCount = doc.groups.reduce((n, g) => n + g.members.length, 0);

  return (
    <div className="space-y-4">
      {questionIndex >= 0 ? (
        <nav
          aria-label="Question navigation"
          className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 text-sm"
        >
          {prevQuestion ? (
            <InlineRouterLink
              to={gradingHref(prevQuestion.id)}
              onClick={(e) => {
                if (!confirmDiscardIfDirty()) e.preventDefault();
              }}
              className="min-w-0 max-w-full break-words sm:max-w-56"
            >
              ← {prevQuestion.title}
            </InlineRouterLink>
          ) : (
            <span />
          )}
          <span className="text-slate-600">
            Question {questionIndex + 1} of {leafQuestions.length}
          </span>
          <span className="flex min-w-0 max-w-full flex-wrap items-center justify-end gap-2">
            {nextUngradedMember ? (
              <Button variant="text" size="sm"
                type="button"
                onClick={() => requestExpandAttempt(nextUngradedMember.attempt_id)}
                title="Next ungraded student (z)"
              className="text-amber-800 hover:bg-amber-100">
                Next ungraded
              </Button>
            ) : null}
            {nextQuestion ? (
              <InlineRouterLink
                to={gradingHref(nextQuestion.id)}
                onClick={(e) => {
                  if (!confirmDiscardIfDirty()) e.preventDefault();
                }}
                className="min-w-0 max-w-full break-words sm:max-w-56"
              >
                {nextQuestion.title} →
              </InlineRouterLink>
            ) : (
              <span />
            )}
            <GradingShortcutHelpButton onOpen={openHelp} />
          </span>
        </nav>
      ) : null}
      <div>
        <div className="mt-1 flex flex-wrap items-center gap-3">
          <h1 className="min-w-0 max-w-full text-2xl font-semibold break-words text-slate-900 [overflow-wrap:anywhere]">{question.title}</h1>
          <HelpLink {...STAFF_HELP.quizQuestionGrading} />
          <span className="text-sm text-slate-600">
            {question.points !== null ? formatPoints(question.points) : "—"} · {TYPE_LABELS[question.question_type ?? ""] ?? question.question_type}
          </span>
        </div>
        <QuizStaffCorrectAnswer question={question} answer={doc.correct_answer} />
        {question.body ? (
          <div className="mt-2 max-w-3xl text-sm text-slate-600">
            <AnnotationMarkdown text={question.body} />
          </div>
        ) : null}
        <p className="mt-1 text-sm text-slate-600">
          {formatAttempts(totalCount)} · {gradedCount} graded or
          excluded · {doc.groups.length} answer group
          {doc.groups.length === 1 ? "" : "s"}. Students with the same answer are
          grouped so one grade can be applied to the whole group.
        </p>
      </div>

      {visibleRegradeRequest ? (
        <RegradeRequestContext
          request={visibleRegradeRequest}
          itemLabel={question.title}
          timeZone={timeZone}
        >
          <div className="mt-3 text-sm text-slate-700">
            <p>
              {visibleRegradeRequest.target.grade === null
                ? "No grade on this attempt yet."
                : visibleRegradeRequest.target.grade.state === "excluded"
                  ? "Excluded from grading."
                  : visibleRegradeRequest.target.grade.state !== "graded" ||
                      visibleRegradeRequest.target.grade.points === null
                    ? "Not yet graded."
                    : `Current score ${formatScoreOutOf(visibleRegradeRequest.target.grade.points, visibleRegradeRequest.target.grade.max_points)}`}
              {visibleRegradeRequest.target.grade?.last_grader_email
                ? ` · last graded by ${visibleRegradeRequest.target.grade.last_grader_email}`
                : ""}
            </p>
            <div className="mt-3">
              <QuizRegradeResolveControls
                courseId={courseId}
                quizId={qid}
                detail={visibleRegradeRequest}
                showResolutionNote={false}
                onResolved={(updated) => {
                  setRegradeRequest(updated);
                  void load();
                }}
                onStale={refreshRegradeRequest}
              />
            </div>
          </div>
        </RegradeRequestContext>
      ) : regradeRequestError ? (
        <InlineError>{regradeRequestError}</InlineError>
      ) : null}

      {error ? (
        <InlineError>{error}</InlineError>
      ) : null}

      {doc.groups.length === 0 ? (
        <EmptyState
          title="No attempts yet"
          description="Learner attempts will appear here once students answer this question."
        />
      ) : (
        <div className="space-y-4">
          {doc.groups.map((group) => (
            <AnswerGroupCard
              key={group.key ?? "__unanswered__"}
              courseId={courseId}
              quizId={quiz.id}
              timeZone={timeZone}
              questionId={question.id}
              question={question}
              group={group}
              focusAttemptId={visibleRegradeRequest?.attempt.id ?? null}
              expandedAttemptId={expandedAttemptId}
              onExpandAttempt={requestExpandAttempt}
              nextUngradedAfter={ungradedAfter}
              onEditorDirty={handleEditorDirty}
              registerEditorActions={registerEditorActions}
              onChanged={() => {
                void load();
                refreshRegradeRequest();
              }}
            />
          ))}
        </div>
      )}
      <GradingShortcutHelpDialog
        open={helpOpen}
        onClose={() => setHelpOpen(false)}
        saveShortcutsAvailable
        entries={[
          { keys: "← / →", description: "Previous / next student" },
          { keys: ", / .", description: "Previous / next question", characterKey: true },
          { keys: "z", description: "Next ungraded student", characterKey: true },
          { keys: "Ctrl/⌘+S", description: "Save the open grade editor" },
          { keys: "Ctrl/⌘+Enter", description: "Save and edit the next ungraded student" },
          { keys: "?", description: "This help", characterKey: true },
        ]}
      />
    </div>
  );
}

function AnswerGroupCard({
  courseId,
  quizId,
  timeZone = null,
  questionId,
  question,
  group,
  focusAttemptId,
  expandedAttemptId,
  onExpandAttempt,
  nextUngradedAfter,
  onEditorDirty,
  registerEditorActions,
  onChanged,
}: {
  courseId: string;
  quizId: number;
  timeZone?: string | null;
  questionId: number;
  question: QuizQuestionGradeGroups["question"];
  group: QuizAnswerGroup;
  focusAttemptId: number | null;
  expandedAttemptId: number | null;
  onExpandAttempt: (attemptId: number | null) => void;
  nextUngradedAfter: (currentAttemptId: number | null) => QuizGroupMember | null;
  onEditorDirty: (attemptId: number, dirty: boolean) => void;
  registerEditorActions: (actions: QuizGradeEditorActions | null) => void;
  onChanged: () => void;
}) {
  const isShared = group.key !== null && !group.key.startsWith("file:");
  const [selected, setSelected] = useState<Set<number>>(
    () => new Set(group.members.map((m) => m.attempt_id)),
  );
  const [points, setPoints] = useState("");
  const [comment, setComment] = useState("");
  const [excluded, setExcluded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const toggle = (attemptId: number) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(attemptId)) next.delete(attemptId);
      else next.add(attemptId);
      return next;
    });
  };

  const apply = async () => {
    if (selected.size === 0) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const trimmed = points.trim();
      const body: Parameters<typeof applyQuizQuestionGrade>[3] = {
        targets: group.members
          .filter((m) => selected.has(m.attempt_id))
          .map((m) => ({
            attempt_id: m.attempt_id,
            expected_revision: m.grade?.revision ?? 0,
          })),
        comment,
      };
      // Omitted (not false) so the backend preserves each member's current
      // exclusion state — a shared comment/score cannot silently un-exclude.
      if (excluded) body.excluded = true;
      if (!excluded && trimmed !== "") body.points = trimmed;
      const res = await applyQuizQuestionGrade(courseId, quizId, questionId, body);
      const saved = res.results.filter((r) => r.status === "saved").length;
      const conflicts = res.results.filter((r) => r.status === "conflict").length;
      const invalid = res.results.filter(
        (r) => r.status === "invalid" || r.status === "missing",
      ).length;
      const parts = [`Applied to ${formatAttempts(saved)}.`];
      if (conflicts) parts.push(`${conflicts} had a stale grade — reload and retry.`);
      if (invalid) parts.push(`${invalid} could not be graded.`);
      setNotice(parts.join(" "));
      onChanged();
    } catch (e) {
      setError(errorDetail(e, "Could not apply the grade."));
    } finally {
      setBusy(false);
    }
  };

  const first = group.members[0];

  return (
    <section className="rounded-lg border border-slate-200 bg-white">
      <div className="border-b border-slate-200 px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="min-w-0 max-w-full text-sm font-semibold break-words text-slate-800 [overflow-wrap:anywhere]">
            {group.members.length} student{group.members.length === 1 ? "" : "s"}
            {isShared ? " gave this answer" : ` — ${group.label}`}
          </h2>
          {isShared && first ? (
            <div className="min-w-0 w-full max-w-xl text-sm text-slate-700 sm:w-auto sm:flex-1">
              <QuizAutoGradedResponse
                node={question}
                response={first.response}
                feedback={group.answer_feedback ?? undefined}
                showExpectedAnswer={false}
              />
            </div>
          ) : null}
        </div>
      </div>

      <div className="space-y-3 px-4 py-3">
        <fieldset>
          <legend className="text-xs font-medium text-slate-600">
            Apply a shared grade to selected students
          </legend>
          <div className="mt-2 flex flex-wrap items-end gap-3">
            <label className="text-sm">
              <span className="mb-1 block text-slate-600">
                Points (blank = keep current scores, comment only)
              </span>
              <input
                type="text"
                inputMode="decimal"
                value={points}
                disabled={excluded}
                onChange={(e) => setPoints(e.target.value)}
                className="w-28 rounded border border-slate-300 px-2 py-1 disabled:bg-slate-100"
                aria-label="Shared points for this answer group"
              />
            </label>
            <label className="min-w-48 flex-1 text-sm">
              <span className="mb-1 block text-slate-600">Comment</span>
              <input
                type="text"
                value={comment}
                onChange={(e) => setComment(e.target.value)}
                className="w-full rounded border border-slate-300 px-2 py-1"
                aria-label="Shared grade comment for this answer group"
              />
            </label>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={excluded}
                onChange={(e) => setExcluded(e.target.checked)}
              />
              Exclude
            </label>
            <Button
              variant="primary"
              size="md"
              type="button"
              disabled={busy || selected.size === 0}
              onClick={() => void apply()}
            >
              {busy
                ? "Applying…"
                : `Apply to ${selected.size} selected`}
            </Button>
          </div>
          {error ? (
            <InlineError className="mt-2">{error}</InlineError>
          ) : null}
          {notice ? (
            <p role="status" className="mt-2 text-sm text-green-700">
              {notice}
            </p>
          ) : null}
        </fieldset>

        <ul className="divide-y divide-slate-100">
          {group.members.map((member) => (
            <GroupMemberRow
              key={member.attempt_id}
              member={member}
              showResponse={!isShared}
              question={question}
              checked={selected.has(member.attempt_id)}
              expanded={expandedAttemptId === member.attempt_id}
              disputed={member.attempt_id === focusAttemptId}
              onToggle={() => toggle(member.attempt_id)}
              onExpand={() =>
                onExpandAttempt(
                  expandedAttemptId === member.attempt_id ? null : member.attempt_id,
                )
              }
              onEditorDirty={onEditorDirty}
              registerEditorActions={registerEditorActions}
              onSaveAndNext={
                nextUngradedAfter(member.attempt_id)
                  ? () => {
                      const target = nextUngradedAfter(member.attempt_id);
                      if (target) onExpandAttempt(target.attempt_id);
                    }
                  : undefined
              }
              courseId={courseId}
              quizId={quizId}
              timeZone={timeZone}
              questionId={questionId}
              maxPoints={question.points}
              onSaved={onChanged}
            />
          ))}
        </ul>
      </div>
    </section>
  );
}

function GroupMemberRow({
  member,
  showResponse,
  question,
  checked,
  expanded,
  disputed = false,
  onToggle,
  onExpand,
  courseId,
  quizId,
  timeZone = null,
  questionId,
  maxPoints,
  onSaved,
  onSaveAndNext,
  onEditorDirty,
  registerEditorActions,
}: {
  member: QuizGroupMember;
  showResponse: boolean;
  question: QuizQuestionGradeGroups["question"];
  checked: boolean;
  expanded: boolean;
  disputed?: boolean;
  onToggle: () => void;
  onExpand: () => void;
  courseId: string;
  quizId: number;
  timeZone?: string | null;
  questionId: number;
  maxPoints: string | null;
  onSaved: () => void;
  onSaveAndNext?: () => void;
  onEditorDirty: (attemptId: number, dirty: boolean) => void;
  registerEditorActions: (actions: QuizGradeEditorActions | null) => void;
}) {
  const name = member.student_name || `Learner #${member.enrollment_id}`;
  return (
    <li id={`quiz-grading-attempt-${member.attempt_id}`} className="py-2">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <input
          type="checkbox"
          checked={checked}
          onChange={onToggle}
          aria-label={`Include ${name} in shared grade`}
        />
        <span className="min-w-0 max-w-full font-medium [overflow-wrap:anywhere]">{name}</span>
        <span className="text-slate-600">
          {member.attempt_state === "submitted" ? "Submitted" : "In progress"}
          {member.submitted_at
            ? ` · ${formatDateTimeInTimeZone(member.submitted_at, timeZone)}`
            : ""}
        </span>
        <span className="text-slate-600">{quizGradeSummary(member.grade)}</span>
        {disputed ? (
          <span className="rounded bg-sky-100 px-1.5 py-0.5 text-xs font-medium text-sky-800">
            regrade request
          </span>
        ) : null}
        <Button variant="text" size="sm"
          type="button"
          onClick={onExpand}
          aria-expanded={expanded}
        >
          {expanded ? "Hide grade editor" : "Edit grade"}
        </Button>
      </div>
      {showResponse ? (
        <div className="mt-1 pl-7 text-sm text-slate-700">
          <QuizResponseValue node={question} response={member.response} />
        </div>
      ) : null}
      {expanded ? (
        <QuizGradeEditor
          courseId={courseId}
          quizId={quizId}
          attemptId={member.attempt_id}
          questionId={questionId}
          maxPoints={maxPoints}
          grade={member.grade ?? undefined}
          onSaved={onSaved}
          onSaveAndNext={onSaveAndNext}
          onDirtyChange={(dirty) => onEditorDirty(member.attempt_id, dirty)}
          registerActions={registerEditorActions}
        />
      ) : null}
    </li>
  );
}
