import { useEffect, useMemo, useState } from "react";

import {
  getLearnerAttemptFiles,
  type SourceFilesDocument,
  type StudentAnnotation,
} from "../api/client";
import { AnnotationMarkdown } from "./AnnotationMarkdown";
import { AnnotatedSourceView, describeCharRange } from "./AnnotatedSourceView";
import { FileTree } from "./FileTree";
import { EmptyState, ErrorState, LoadingState } from "./states";

function errorDetail(e: unknown, fallback: string): string {
  return e instanceof Error ? e.message : fallback;
}

interface LearnerAttemptReviewProps {
  courseId: string;
  projectId: number;
  attemptId: number;
  annotations: StudentAnnotation[];
}

/**
 * Post-release learner view of an attempt's submitted source and the
 * instructor's annotations — mirrors the staff "Source & annotations"
 * panel read-only: file tree, syntax-highlighted viewer with marked
 * ranges, and a clickable annotation list that jumps to each span.
 */
export function LearnerAttemptReview({
  courseId,
  projectId,
  attemptId,
  annotations,
}: LearnerAttemptReviewProps) {
  const [files, setFiles] = useState<SourceFilesDocument | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [selectedAnnotationId, setSelectedAnnotationId] = useState<number | null>(null);
  const [pendingJump, setPendingJump] = useState<{
    path: string;
    offset: number;
  } | null>(null);

  useEffect(() => {
    let cancelled = false;
    getLearnerAttemptFiles(courseId, projectId, attemptId)
      .then((doc) => {
        if (cancelled) return;
        // Clear any prior load failure so a successful retry actually
        // leaves the error panel.
        setError(null);
        setFiles(doc);
        setSelectedPath(
          (cur) =>
            cur ??
            doc.files.find((f) => f.text !== null)?.path ??
            doc.files[0]?.path ??
            null,
        );
      })
      .catch((e) => {
        if (!cancelled) setError(errorDetail(e, "Failed to load source files."));
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, projectId, attemptId, reloadKey]);

  const fileByPath = useMemo(
    () => new Map((files?.files ?? []).map((f) => [f.path, f])),
    [files],
  );
  const fileTexts = useMemo(() => {
    const map: Record<string, string | null> = {};
    for (const f of files?.files ?? []) map[f.path] = f.text;
    return map;
  }, [files]);

  const currentFile = selectedPath ? (fileByPath.get(selectedPath) ?? null) : null;
  const currentAnnotations = useMemo(
    () => annotations.filter((a) => a.file_path === selectedPath),
    [annotations, selectedPath],
  );
  const currentRanges = useMemo(
    () =>
      currentAnnotations.map(
        (a) => [a.start_offset, a.end_offset] as [number, number],
      ),
    [currentAnnotations],
  );
  const selectedAnnotation = annotations.find((a) => a.id === selectedAnnotationId) ?? null;
  const selectedRange =
    selectedAnnotation && selectedAnnotation.file_path === selectedPath
      ? ([selectedAnnotation.start_offset, selectedAnnotation.end_offset] as [
          number,
          number,
        ])
      : null;

  function jumpToAnnotation(annotation: StudentAnnotation) {
    setSelectedAnnotationId((prev) => (prev === annotation.id ? null : annotation.id));
    if (fileByPath.has(annotation.file_path)) {
      setSelectedPath(annotation.file_path);
    }
    setPendingJump({ path: annotation.file_path, offset: annotation.start_offset });
  }

  // Deselect the chosen annotation on outside mousedown or Escape.
  useEffect(() => {
    if (selectedAnnotationId === null) return;
    function onDown(e: globalThis.MouseEvent) {
      if (!(e.target as Element).closest?.("[data-annotation-id]")) {
        setSelectedAnnotationId(null);
      }
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") setSelectedAnnotationId(null);
    }
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [selectedAnnotationId]);

  if (error) {
    return (
      <div className="mt-3">
        <ErrorState detail={error} onRetry={() => setReloadKey((k) => k + 1)} />
      </div>
    );
  }
  if (!files) {
    return <LoadingState label="Loading source files…" />;
  }
  if (files.files.length === 0) {
    return <p className="mt-3 text-sm text-slate-500">No source files available.</p>;
  }

  return (
    <div className="mt-4">
      <h3 className="text-sm font-semibold">Source &amp; annotations</h3>
      <div className="mt-2 grid gap-4 md:grid-cols-[16rem_1fr]">
        <FileTree
          className="max-h-96 overflow-auto rounded border border-slate-200 p-2"
          items={files.files.map((f) => ({
            path: f.path,
            selected: currentFile?.path === f.path,
            label: f.text === null ? "(binary)" : undefined,
          }))}
          onSelect={setSelectedPath}
        />
        <div>
          {currentFile ? (
            currentFile.text === null ? (
              <p className="text-sm text-slate-500">
                {currentFile.path} is binary ({currentFile.size} bytes) and cannot be
                displayed.
              </p>
            ) : (
              <AnnotatedSourceView
                filePath={currentFile.path}
                text={currentFile.text}
                ranges={currentRanges}
                annotations={currentAnnotations}
                selectedRange={selectedRange}
                jumpOffset={
                  pendingJump?.path === currentFile.path ? pendingJump.offset : null
                }
                onJumpComplete={() => setPendingJump(null)}
              />
            )
          ) : (
            <EmptyState title="Select a file" />
          )}
        </div>
      </div>
      {annotations.length > 0 ? (
        <div className="mt-4 border-t border-slate-100 pt-3">
          <p className="mb-2 text-xs font-semibold text-slate-600">
            Annotations ({annotations.length})
          </p>
          <ul className="space-y-2">
            {annotations.map((a) => {
              const fileText = fileTexts[a.file_path];
              const location =
                fileText != null
                  ? describeCharRange(fileText, a.start_offset, a.end_offset)
                  : `chars ${a.start_offset}–${a.end_offset}`;
              const isSelected = selectedAnnotationId === a.id;
              // Mouse users can click anywhere on the card; keyboard users
              // activate the location button, whose native click bubbles to
              // the same single handler. Only link clicks inside the body
              // are stopped, so following a reference does not also jump.
              return (
                <li
                  key={a.id}
                  data-annotation-id={a.id}
                  className={`cursor-pointer rounded border border-slate-200 bg-white p-3 text-sm hover:bg-slate-50 ${
                    isSelected ? "bg-violet-50 ring-2 ring-violet-400" : ""
                  }`}
                  onClick={() => jumpToAnnotation(a)}
                >
                  <button
                    type="button"
                    aria-pressed={isSelected}
                    aria-label={`Jump to annotation at ${a.file_path} ${location}`}
                    className="rounded font-mono text-xs text-slate-500 focus-visible:outline-2 focus-visible:outline-violet-600"
                  >
                    {a.file_path} · {location}
                  </button>
                  <div
                    className="mt-0.5"
                    onClick={(e) => {
                      if ((e.target as Element).closest("a")) e.stopPropagation();
                    }}
                  >
                    <AnnotationMarkdown text={a.body} />
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
