import { useEffect, useState } from "react";
import { useParams } from "react-router";

import { ApiError, getPdfAssignmentByAssignmentId, type PdfAssignment } from "../api/client";
import { ErrorState, LoadingState } from "../components/states";
import { STAFF_HELP } from "../lib/helpTargets";
import { OutlinePage } from "./OutlinePage";

/**
 * PDF-assignment outline/rubric authoring (M7): the outline endpoints are
 * keyed by the underlying LMS assignment id, so this wrapper resolves the
 * PdfAssignment profile first, then renders the shared OutlinePage with
 * assignment-tab chrome (no exam template link).
 */
export function PdfAssignmentOutlinePage() {
  const { courseId = "", assignmentId = "" } = useParams<{
    courseId: string;
    assignmentId: string;
  }>();
  const aid = Number(assignmentId);
  const [pdf, setPdf] = useState<PdfAssignment | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    if (!courseId || Number.isNaN(aid)) return;
    let cancelled = false;
    getPdfAssignmentByAssignmentId(courseId, aid)
      .then((p) => {
        if (!cancelled) setPdf(p);
      })
      .catch((e) => {
        if (cancelled) return;
        setError(
          e instanceof ApiError
            ? e.message
            : e instanceof Error
              ? e.message
              : "Failed to load assignment.",
        );
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, aid, reloadKey]);

  if (error) {
    return (
      <ErrorState
        detail={error}
        onRetry={() => {
          setPdf(null);
          setError(null);
          setReloadKey((k) => k + 1);
        }}
      />
    );
  }
  if (!pdf) {
    return <LoadingState label="Loading assignment…" />;
  }
  return (
    <OutlinePage
      assignmentId={pdf.assignment_id}
      chrome={{ templateTo: null, help: STAFF_HELP.pdfOutline }}
    />
  );
}
