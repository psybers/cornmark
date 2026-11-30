import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import {
  ApiError,
  getCourse,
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
import { CourseTabs } from "../components/CourseTabs";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { usePageTitle } from "../lib/usePageTitle";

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

function fmtDateTime(value: string | null): string {
  if (!value) return "";
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toLocaleString();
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
  const [courseName, setCourseName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<number, QuizAnswerDraft>>({});
  const [previewFiles, setPreviewFiles] = useState<Record<number, string>>({});

  const load = useCallback(async () => {
    if (!courseId || Number.isNaN(qid)) {
      setError("Quiz not found.");
      return;
    }
    try {
      const [doc, course] = await Promise.all([
        getQuizPreview(courseId, qid),
        getCourse(courseId),
      ]);
      setPreview(doc);
      setCourseName(course.name);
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

  if (error && !preview) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!preview) {
    return <LoadingState label="Loading quiz preview…" />;
  }

  const leaves = (preview.questions ?? []).filter((n) => n.kind === "leaf");

  return (
    <div className="space-y-6">
      <CourseTabs courseName={courseName} active="quizzes" helpSlug="quizzes-staff" />
      <div>
        <Link
          to={`/courses/${courseId}/quizzes/${preview.id}`}
          className="text-sm text-sky-700 hover:underline"
        >
          ← {preview.title}
        </Link>
        <div className="mt-1 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold text-slate-900">Student preview</h1>
          <span className="text-sm text-slate-500">{preview.points_possible} pts</span>
          <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600">
            {STATE_LABELS[preview.state] ?? preview.state}
          </span>
        </div>
        <p className="mt-1 text-sm text-slate-600">
          {preview.points_possible} points
          {preview.opens_at ? ` · Opens ${fmtDateTime(preview.opens_at)}` : ""}
          {preview.due_at ? ` · Due ${fmtDateTime(preview.due_at)}` : ""}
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
        <p role="alert" className="text-sm text-red-700">
          {error}
        </p>
      ) : null}

      <ol className="space-y-6">
        {(preview.questions ?? []).map((node) =>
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
              <h3 className="mb-2 font-semibold">{node.title}</h3>
              <QuizQuestionAnswer
                node={node}
                saved={savedFor(node)}
                writable
                status="idle"
                draft={drafts[node.id] ?? initialAnswerDraft(node)}
                onDraft={(d) => onDraft(node, d)}
                onFile={(f) => onFile(node, f)}
                fileBusy={false}
                fileStatus="idle"
                courseId={courseId}
                quizId={qid}
                preview
              />
            </li>
          ),
        )}
      </ol>

      {leaves.length === 0 ? (
        <EmptyState title="No questions" description="This quiz has no questions yet." />
      ) : null}
    </div>
  );
}
