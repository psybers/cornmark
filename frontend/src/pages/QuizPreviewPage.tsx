import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  getQuizPreview,
  type LearnerQuizDetail,
  type LearnerQuizQuestionNode,
  type LearnerQuizSavedResponse,
} from "../api/client";
import { AnnotationMarkdown } from "../components/AnnotationMarkdown";
import {
  initialAnswerDraft,
  QuizQuestionAnswer,
  type QuizAnswerDraft,
} from "../components/QuizQuestionAnswer";
import { QuizSectionNav } from "../components/QuizSectionNav";
import { HelpLink } from "../components/HelpLink";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { buildQuizSections } from "../lib/quizSections";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import { formatPoints } from "../lib/points";

const STATE_LABELS: Record<string, string> = {
  draft: "Draft",
  published: "Published",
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

function fmtDateTime(value: string | null, timeZone?: string | null): string {
  return value ? formatDateTimeInTimeZone(value, timeZone) : "";
}

export function QuizPreviewPage() {
  usePageTitle("Quiz preview");
  const { courseId: courseIdParam, quizId } = useParams<{
    courseId: string;
    quizId: string;
  }>();
  const courseId = courseIdParam ?? "";
  const qid = Number(quizId ?? "");

  const [preview, setPreview] = useState<LearnerQuizDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<number, QuizAnswerDraft>>({});
  const [previewFiles, setPreviewFiles] = useState<Record<number, string>>({});
  const [sectionIndex, setSectionIndex] = useState(0);

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(qid)) {
      setError("Quiz not found.");
      return;
    }
    try {
      const doc = await getQuizPreview(courseId, qid);
      setPreview(doc);
      setSectionIndex(0);
      const nextDrafts: Record<number, QuizAnswerDraft> = {};
      for (const node of doc.questions) {
        if (node.kind === "leaf") {
          nextDrafts[node.id] = initialAnswerDraft(node);
        }
      }
      setDrafts(nextDrafts);
      setPreviewFiles({});
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load quiz preview."));
    }
  }, [courseId, qid]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  const onDraft = useCallback((node: LearnerQuizQuestionNode, draft: QuizAnswerDraft) => {
    setDrafts((prev) => ({ ...prev, [node.id]: draft }));
  }, []);

  const onFile = useCallback((node: LearnerQuizQuestionNode, file: File | null) => {
    setPreviewFiles((prev) => {
      const next = { ...prev };
      if (file) {
        next[node.id] = file.name;
      } else {
        delete next[node.id];
      }
      return next;
    });
  }, []);

  const savedFor = useCallback(
    (node: LearnerQuizQuestionNode): LearnerQuizSavedResponse | undefined => {
      const filename = previewFiles[node.id];
      if (!filename) return undefined;
      return {
        question_id: node.id,
        revision: 0,
        payload: {},
        has_file: true,
        file_filename: filename,
      };
    },
    [previewFiles],
  );

  // Same group pagination the learner sees (quiz.paginate_by_group).
  const sections = useMemo(
    () =>
      preview?.paginate_by_group === true
        ? buildQuizSections(preview.questions ?? [])
        : [],
    [preview],
  );
  const paginated = sections.length > 0;
  const safeSectionIndex =
    sections.length > 0 ? Math.min(sectionIndex, sections.length - 1) : 0;
  const contentRef = useRef<HTMLDivElement | null>(null);
  const sectionHeadingRef = useRef<HTMLHeadingElement | null>(null);
  const focusSectionHeading = useRef(false);
  const prevSectionIndex = useRef<number | null>(null);
  useEffect(() => {
    if (
      prevSectionIndex.current !== null &&
      prevSectionIndex.current !== safeSectionIndex
    ) {
      contentRef.current?.scrollIntoView?.({ block: "start" });
      if (focusSectionHeading.current) {
        focusSectionHeading.current = false;
        sectionHeadingRef.current?.focus();
      }
    }
    prevSectionIndex.current = safeSectionIndex;
  }, [safeSectionIndex]);
  const goToSection = useCallback(
    (index: number, via: "step" | "jump") => {
      if (via === "jump") {
        if (index === sectionIndex) {
          // Same page: no state change means no effect run, so move
          // focus directly rather than queuing a stale focus request
          // that a later step navigation would wrongly consume.
          sectionHeadingRef.current?.focus();
        } else {
          focusSectionHeading.current = true;
        }
      }
      setSectionIndex(index);
    },
    [sectionIndex],
  );

  if (error && !preview) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!preview) {
    return <LoadingState label="Loading quiz preview…" />;
  }

  const leaves = (preview.questions ?? []).filter((n) => n.kind === "leaf");
  const section = paginated ? sections[safeSectionIndex] : null;

  const renderOutlineNode = (node: LearnerQuizQuestionNode) =>
    node.kind === "group" ? (
      <li key={node.id}>
        <h2
          className="text-lg font-semibold"
          style={{ marginLeft: `${node.depth * 1.25}rem` }}
        >
          {node.title}
        </h2>
        {node.body ? (
          <div className="text-sm text-slate-600" style={{ marginLeft: `${node.depth * 1.25}rem` }}>
            <AnnotationMarkdown text={node.body} />
          </div>
        ) : null}
      </li>
    ) : (
      <li
        key={node.id}
        className="rounded-lg border border-slate-200 bg-white p-5"
        style={{ marginLeft: `${node.depth * 1.25}rem` }}
      >
        <h3 id={`quiz-question-${qid}-${node.id}-title`} className="mb-2 font-semibold">
          {node.title}
        </h3>
        <QuizQuestionAnswer
          node={node}
          titleId={`quiz-question-${qid}-${node.id}-title`}
          saved={savedFor(node)}
          writable
          status="idle"
          draft={drafts[node.id] ?? initialAnswerDraft(node)}
          onDraft={(d) => onDraft(node, d)}
          onFile={(f) => onFile(node, f)}
          fileBusy={false}
          fileStatus="idle"
          maxFileSizeBytes={preview.max_file_upload_bytes}
          courseId={courseId}
          quizId={qid}
          preview
        />
      </li>
    );

  return (
    <div className="space-y-6">
      <div>
        <p className="text-sm font-medium text-slate-600">{preview.title}</p>
        <div className="mt-1 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold text-slate-900">Student preview</h1>
          <HelpLink {...STAFF_HELP.quizPreview} />
          <span className="text-sm text-slate-600">{formatPoints(preview.points_possible)}</span>
          <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">
            {STATE_LABELS[preview.state] ?? preview.state}
          </span>
          <Link
            to={`/courses/${courseId}/quizzes/${qid}/outline`}
            className="ml-auto rounded bg-sky-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-800"
          >
            Back
          </Link>
        </div>
        <p className="mt-1 text-sm text-slate-600">
          {formatPoints(preview.points_possible)}
          {preview.opens_at ? ` · Opens ${fmtDateTime(preview.opens_at, preview.time_zone)}` : ""}
          {preview.due_at ? ` · Due ${fmtDateTime(preview.due_at, preview.time_zone)}` : ""}
        </p>
        <div className="mt-3 rounded-lg border border-sky-200 bg-sky-50 px-4 py-3 text-sm text-sky-900">
          Preview only — this is the learner-safe quiz document. Answers are not
          saved and no attempt is created.
          {preview.state !== "published"
            ? " Students cannot open this quiz until it is published."
            : ""}
        </div>
        {preview.description ? (
          <div className="mt-3 text-sm text-slate-700">
            <AnnotationMarkdown text={preview.description} />
          </div>
        ) : null}
      </div>

      {error ? (
        <InlineError>{error}</InlineError>
      ) : null}

      {paginated && sections.length > 1 && section ? (
        <QuizSectionNav
          sections={sections}
          index={safeSectionIndex}
          onSelect={goToSection}
        />
      ) : null}

      {paginated && section ? (
        <div ref={contentRef} className="space-y-4">
          {section.group ? (
            <div>
              <h2 ref={sectionHeadingRef} tabIndex={-1} className="text-lg font-semibold outline-none focus-visible:outline-2 focus-visible:outline-sky-600">{section.group.title}</h2>
              {section.group.body ? (
                <div className="text-sm text-slate-600">
                  <AnnotationMarkdown text={section.group.body} />
                </div>
              ) : null}
            </div>
          ) : sections.length > 1 ? (
            <h2 ref={sectionHeadingRef} tabIndex={-1} className="text-lg font-semibold outline-none focus-visible:outline-2 focus-visible:outline-sky-600">{section.title}</h2>
          ) : null}
          <ol className="space-y-6">
            {[...section.nodes, ...section.ungroupedTail].map(renderOutlineNode)}
          </ol>
        </div>
      ) : (
        <ol className="space-y-6">
          {(preview.questions ?? []).map(renderOutlineNode)}
        </ol>
      )}

      {leaves.length === 0 ? (
        <EmptyState title="No questions" description="This quiz has no questions yet." />
      ) : null}
    </div>
  );
}
