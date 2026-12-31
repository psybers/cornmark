/**
 * Grading workspace (P07-01): split-pane PDF viewer.
 *
 * Left pane renders one page of the selected submission file through the
 * authenticated private download endpoint; right pane lists the leaf
 * questions that key saved views. Saved file/page/zoom/normalized anchor
 * persist per user+version+question; rotation persists per user+file.
 * Full grading controls (rubric inputs, marks, navigation between
 * submissions) are later Phase 7 tasks.
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  useBlocker,
  useBeforeUnload,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router";

import {
  ApiError,
  acquireGradingClaim,
  examPacketFileUrl,
  getExamRegradeRequest,
  getGradingProgress,
  getGradingQueue,
  getGradingWorkspace,
  getNextUngraded,
  getFileRotation,
  getCourse,
  getOutline,
  getViewerState,
  putGradingVersionSelection,
  saveFileRotation,
  saveViewerState,
  type ExamRegradeRequestDetail,
  type GradingProgress,
  type GradingQueue,
  type GradingWorkspace,
  type InkVariant,
  type ViewerStateResponse,
} from "../api/client";
import { InlineRouterLink } from "../components/InlineLink";
import { isModifiedKeyEvent, isShortcutOwnedByTarget } from "../lib/keyboard";
import { useCharacterShortcutsEnabled } from "../lib/shortcutPreferences";
import { ExamRegradeResolveControls } from "../components/ExamRegradeResolve";
import { GradingControls } from "../components/GradingControls";
import {
  GradingShortcutHelpButton,
  GradingShortcutHelpDialog,
} from "../components/GradingWorkspaceShortcuts";
import { HelpLink } from "../components/HelpLink";
import { InkToggle } from "../components/InkToggle";
import { ModalDialog } from "../components/ModalDialog";
import { PageSelectionsEditor } from "../components/PageSelectionsEditor";
import { RegradeRequestContext } from "../components/RegradeRequestContext";
import {
  MAX_ZOOM as PDF_MAX_ZOOM,
  MIN_ZOOM as PDF_MIN_ZOOM,
  PdfPane,
  rotateRegionRect,
} from "../components/PdfPane";
import { QuestionRegionDescription } from "../components/QuestionRegionDescription";
import { isInsideScrollRegion, ScrollRegion } from "../components/ScrollRegion";
import { StaffFileTranscript } from "../components/StaffFileTranscript";
import { EmptyState, ErrorState, InlineError, LoadingState } from "../components/states";
import { StatusText } from "../components/StatusText";
import { STAFF_HELP } from "../lib/helpTargets";
import { usePageTitle } from "../lib/usePageTitle";
import {
  sharedGradingPath,
  useSharedGradingRouteKind,
} from "../lib/sharedGradingPaths";
import { formatLocalDateTime } from "../lib/timezone";
import { Button } from "../components/Button";

function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return fallback;
}

const fileUrl = (courseId: string, fileId: number) =>
  `/api/v1/courses/${courseId}/submission-files/${fileId}/`;

// Stable empty list: a fresh `[]` per render would retrigger the
// editor's resync-on-identity-change logic forever.
const EMPTY_PAGE_SELECTIONS: NonNullable<GradingWorkspace["page_selections"]> = [];

function ProgressBar({
  label,
  pct,
  detail,
}: {
  label: string;
  pct: number | null;
  detail?: string;
}) {
  const value = pct === null ? null : Math.max(0, Math.min(100, pct));
  return (
    <span className="inline-flex items-center gap-1">
      <span className="max-w-32 break-words">{label}</span>
      <span
        role="progressbar"
        aria-label={`${label} progress`}
        title={detail}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={value === null ? undefined : Math.round(value)}
        className="inline-block h-1.5 w-14 overflow-hidden rounded bg-slate-200"
      >
        <span
          className="block h-full rounded bg-sky-700"
          style={{ width: `${value ?? 0}%` }}
        />
      </span>
      <span className="tabular-nums">
        {value === null ? "—" : `${Math.round(value)}%`}
      </span>
      {detail ? (
        <span className="text-slate-600">{detail}</span>
      ) : null}
    </span>
  );
}

export function GradingPage() {
  usePageTitle("Grading");
  const { courseId, assignmentId, versionId } = useParams<{
    courseId: string;
    assignmentId: string;
    versionId: string;
  }>();
  const aid = Number(assignmentId);
  const vid = Number(versionId);
  const [searchParams, setSearchParams] = useSearchParams();
  const routeKind = useSharedGradingRouteKind();

  const [workspace, setWorkspace] = useState<GradingWorkspace | null>(null);
  const [leafQuestions, setLeafQuestions] = useState<
    { id: number; title: string; points: string | null }[]
  >([]);
  const [supportsAnswerGroups, setSupportsAnswerGroups] = useState(false);
  // Selected question derives from the URL (falling back to the first
  // leaf), so a navigation blocked by the unsaved-changes guard never
  // diverges local state from the address bar.
  const requestedQuestion = Number(searchParams.get("question"));
  const regradeRequestParam = searchParams.get("regrade_request");
  const regradeRequestId =
    regradeRequestParam !== null && /^\d+$/.test(regradeRequestParam)
      ? Number(regradeRequestParam)
      : null;
  const [regradeRequest, setRegradeRequest] =
    useState<ExamRegradeRequestDetail | null>(null);
  const [regradeRequestError, setRegradeRequestError] = useState<string | null>(
    null,
  );
  // Prefer questions applicable to this student's exam version so the
  // default selection is never an N/A dead-end (ADR 0058).
  const applicableIds = workspace?.applicable_question_ids;
  const isApplicable = (id: number) =>
    applicableIds == null || applicableIds.includes(id);
  const questionId =
    leafQuestions.find((q) => q.id === requestedQuestion && isApplicable(q.id))?.id ??
    leafQuestions.find((q) => isApplicable(q.id))?.id ??
    leafQuestions[0]?.id ??
    null;
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [nextNotice, setNextNotice] = useState<{
    versionId: number;
    questionId: number;
    text: string;
  } | null>(null);
  const [savedNote, setSavedNote] = useState<string | null>(null);

  // Viewer state (controlled).
  const [fileId, setFileId] = useState<number | null>(null);
  const [page, setPage] = useState(1);
  const [zoom, setZoom] = useState(1);
  const [rotation, setRotation] = useState(0);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [numPages, setNumPages] = useState<number | null>(null);
  const [ink, setInk] = useState<InkVariant>("");
  const [restoreAnchor, setRestoreAnchor] = useState<{ x: number; y: number } | null>(null);
  const pageSizeRef = useRef<{ w: number; h: number; page: number } | null>(null);
  // Measures PdfPane's inner viewport (below its toolbar) — the area
  // page content is actually centred within.
  const pdfViewportRef = useRef<HTMLDivElement>(null);
  // One-shot region frame requested when a question has no saved view:
  // applied by onPageSize once the target page has rendered.
  const pendingFrameRef = useRef<{
    page: number;
    rect: [number, number, number, number];
  } | null>(null);
  // Manual page navigation remembers each page's last view — zoom plus
  // a normalised anchor for the viewport centre — so returning restores
  // exactly what was on screen, even across different page sizes. New
  // pages open at 100% centred.
  const pageViewRef = useRef<
    Map<number, { zoom: number; anchorX: number; anchorY: number }>
  >(new Map());
  // The pane's on-screen zoom can lead the committed `zoom` state while
  // a previewed gesture awaits its back-buffer commit; Save view and
  // page memory must record what the user actually sees.
  const displayedZoomRef = useRef(1);
  const handleViewZoom = useCallback((z: number) => {
    displayedZoomRef.current = z;
  }, []);

  // Autosave/navigation guard (P07-03): the controls report dirty state
  // and register a flush that persists pending edits before navigation.
  const [controlsDirty, setControlsDirty] = useState(false);
  // Bumped after an "adjusted" regrade resolution so GradingControls
  // reloads the server result instead of showing a stale snapshot.
  const [controlsReloadKey, setControlsReloadKey] = useState(0);
  const flushRef = useRef<(() => Promise<boolean>) | null>(null);
  const registerFlush = useCallback((fn: (() => Promise<boolean>) | null) => {
    flushRef.current = fn;
  }, []);
  const blocker = useBlocker(controlsDirty);
  const [navError, setNavError] = useState<string | null>(null);
  const navigate = useNavigate();
  const [queue, setQueue] = useState<GradingQueue | null>(null);
  const [timeZone, setTimeZone] = useState<string | null>(null);
  // Assignment-wide progress (P08-03): refreshed on save, window focus,
  // and a periodic poll — no WebSockets.
  const [progress, setProgress] = useState<GradingProgress | null>(null);
  // Set when the latest progress fetch failed; the last good snapshot
  // stays visible but is flagged stale with a retry affordance.
  const [progressError, setProgressError] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [selectionsOpen, setSelectionsOpen] = useState(false);
  const [announcement, setAnnouncement] = useState<{ n: number; text: string }>({
    n: 0,
    text: "",
  });
  const announce = useCallback((text: string) => {
    setAnnouncement((a) => ({ n: a.n + 1, text }));
  }, []);
  // Navigation announcements are deferred until the route actually
  // changes — a navigation stopped by the unsaved-changes blocker (or
  // abandoned via "Stay") must not announce a destination never reached.
  const pendingAnnounceRef = useRef<{
    label: string;
    versionId?: number;
    questionId?: number;
  } | null>(null);
  const nextUngradedRequestSeq = useRef(0);
  const nextUngradedInFlightCellRef = useRef<string | null>(null);
  const currentGradingCellRef = useRef<{
    versionId: number;
    questionId: number | null;
  } | null>(null);
  const dirtyRef = useRef(false);
  useEffect(() => {
    dirtyRef.current = controlsDirty;
  }, [controlsDirty]);
  useEffect(() => {
    currentGradingCellRef.current = { versionId: vid, questionId };
  }, [vid, questionId]);
  useBeforeUnload((event) => {
    if (dirtyRef.current) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  // Initial load: workspace + outline.
  useEffect(() => {
    if (!courseId || !aid || !vid) return;
    let cancelled = false;
    void Promise.resolve().then(() => {
      if (cancelled) return;
      setLoading(true);
      setError(null);
      Promise.all([
        getGradingWorkspace(courseId, aid, vid),
        getOutline(courseId, aid),
        getGradingQueue(courseId, aid),
        getCourse(courseId).catch(() => null),
      ])
        .then(([ws, outline, q, course]) => {
          if (cancelled) return;
          setWorkspace(ws);
          setQueue(q);
          setTimeZone(course?.lms_time_zone ?? null);
          const all = outline.questions;
          const leaves = all
            .filter((q) => !all.some((c) => c.parent_id === q.id))
            .map((q) => ({ id: q.id, title: q.title, points: q.points }));
          setLeafQuestions(leaves);
          setSupportsAnswerGroups(outline.supports_answer_groups);
        })
        .catch((e) => {
          if (!cancelled)
            setError(errorMessage(e, "Failed to load the grading workspace."));
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    });
    return () => {
      cancelled = true;
    };

  }, [courseId, aid, vid]);

  // Progress refresh (P08-03): fetch once, then on window focus and a
  // 30s poll. Failures keep the last good snapshot — progress is
  // advisory and must never break grading.
  const refreshProgress = useCallback(() => {
    if (!courseId || !aid) return;
    getGradingProgress(courseId, aid)
      .then((p) => {
        setProgress(p);
        setProgressError(false);
      })
      .catch(() => setProgressError(true));
  }, [courseId, aid]);

  useEffect(() => {
    refreshProgress();
    const onFocus = () => refreshProgress();
    window.addEventListener("focus", onFocus);
    const timer = window.setInterval(refreshProgress, 30_000);
    return () => {
      window.removeEventListener("focus", onFocus);
      window.clearInterval(timer);
    };
  }, [refreshProgress]);

  const workspaceFiles = workspace?.files;
  const workspaceQuestionRegions = workspace?.question_regions;
  const workspacePageSelections =
    workspace?.page_selections ?? EMPTY_PAGE_SELECTIONS;
  // Latest selections for the view-restore effect: kept in a ref so a
  // selection override does not retrigger viewer-state resets.
  const pageSelectionsRef = useRef(workspacePageSelections);
  useEffect(() => {
    pageSelectionsRef.current = workspacePageSelections;
  }, [workspacePageSelections]);
  // Pages the student/staff selected for the question being graded
  // (P23-01); null when the assignment has no page selections.
  const currentSelectionPages = useMemo(() => {
    if (workspacePageSelections.length === 0 || questionId === null) return null;
    return (
      workspacePageSelections.find((s) => s.question_id === questionId)?.pages ??
      []
    );
  }, [workspacePageSelections, questionId]);
  // The backend bounds selections by the first imported file
  // (position, id order — same as `_version_page_count`), so the
  // picker must offer exactly that file's pages.
  const selectionsPageCount = useMemo(
    () =>
      (workspace?.files ?? []).find((f) => f.status === "imported")
        ?.page_count ?? 0,
    [workspace],
  );

  // When question changes: restore that question's saved view.
  useEffect(() => {
    if (
      !courseId ||
      !aid ||
      !vid ||
      questionId === null ||
      workspaceFiles === undefined ||
      workspaceQuestionRegions === undefined
    )
      return;
    let cancelled = false;

    const firstFile = workspaceFiles.find((f) => f.status === "imported") ?? null;
    // Defaults before the saved-view fetch resolves.
    void Promise.resolve().then(() => {
      if (cancelled) return;
      setSavedNote(null);
      setActionError(null);
      setNumPages(null);
      pageSizeRef.current = null;
      setRestoreAnchor(null);
      setFileId(firstFile?.id ?? null);
      setPage(1);
      setZoom(1);
      setPan({ x: 0, y: 0 });
      pendingFrameRef.current = null;
      pageViewRef.current.clear();
    });

    getViewerState(courseId, aid, vid, questionId)
      .then((state: ViewerStateResponse) => {
        if (cancelled) return;
        setFileId(state.file_id);
        setPage(state.page);
        setZoom(Number(state.zoom));
        setPan({ x: 0, y: 0 });
        setRestoreAnchor({ x: Number(state.anchor_x), y: Number(state.anchor_y) });
      })
      .catch((e) => {
        if (cancelled) return;
        if (e instanceof ApiError && e.status === 404) {
          // No saved view: frame the question's marked template region
          // when the packet layout provides one (uploaded scans only).
          const region = workspaceQuestionRegions[String(questionId)]?.[0];
          if (region) {
            const targetPage = region.page + 1; // template pages are 0-based
            pendingFrameRef.current = {
              page: targetPage,
              rect: region.rect as [number, number, number, number],
            };
            setPage(targetPage);
            return;
          }
          // PDF assignments (P23-01): with no saved view or template
          // region, open on the first page the student selected for
          // this question (single-file uploads → page numbers align).
          const selected = pageSelectionsRef.current.find(
            (s) => s.question_id === questionId,
          )?.pages;
          if (selected && selected.length > 0) {
            setPage(selected[0]);
          }
          return;
        }
        setActionError(errorMessage(e, "Could not restore the saved view."));
      })
      .finally(() => {
      });
    return () => {
      cancelled = true;
    };
  }, [
    courseId,
    aid,
    vid,
    questionId,
    workspaceFiles,
    workspaceQuestionRegions,
  ]);

  // Sequence guard: only the latest refresh may apply its result, so a
  // slow response cannot overwrite state after params change or a newer
  // refresh started. Deliberately does not clear the current request —
  // onStale callers need the banner (and open resolve form) to stay
  // mounted while the snapshot refreshes.
  const regradeRequestSeq = useRef(0);
  const refreshRegradeRequest = useCallback(() => {
    const seq = ++regradeRequestSeq.current;
    if (
      !courseId ||
      !Number.isInteger(aid) ||
      !Number.isInteger(vid) ||
      regradeRequestId === null ||
      !Number.isSafeInteger(regradeRequestId)
    ) {
      return;
    }
    getExamRegradeRequest(courseId, aid, regradeRequestId)
      .then((detail) => {
        if (seq !== regradeRequestSeq.current) return;
        if (
          detail.id !== regradeRequestId ||
          (detail.version.id !== vid && detail.target.version_id !== vid)
        ) {
          setRegradeRequestError(
            "This regrade request belongs to a different attempt version.",
          );
          return;
        }
        setRegradeRequest(detail);
      })
      .catch((e) => {
        if (seq !== regradeRequestSeq.current) return;
        setRegradeRequestError(
          errorMessage(e, "Could not load the regrade request."),
        );
      });
  }, [courseId, aid, vid, regradeRequestId]);

  useEffect(() => {
    let cancelled = false;
    void Promise.resolve().then(() => {
      if (cancelled) return;
      // Param change: drop any stale banner before refetching.
      regradeRequestSeq.current += 1;
      setRegradeRequest(null);
      setRegradeRequestError(null);
      refreshRegradeRequest();
    });
    return () => {
      cancelled = true;
    };
  }, [refreshRegradeRequest]);

  // Per-user rotation preference for the selected file. A failed load is
  // surfaced and Rotate stays disabled so a blind rotate cannot silently
  // overwrite a preference we failed to read.
  const [rotationReady, setRotationReady] = useState(false);
  useEffect(() => {
    if (!courseId || !aid || fileId === null) return;
    let cancelled = false;
    void Promise.resolve().then(() => {
      if (!cancelled) setRotationReady(false);
    });
    getFileRotation(courseId, aid, fileId)
      .then((r) => {
        if (cancelled) return;
        setRotation(r.rotation as 0 | 90 | 180 | 270);
        setRotationReady(true);
      })
      .catch((e) => {
        if (cancelled) return;
        setActionError(
          `Could not load the saved rotation: ${errorMessage(e, "request failed")}`,
        );
      });
    return () => {
      cancelled = true;
    };
  }, [courseId, aid, fileId]);

  // Question switches go through the same navigation blocker as route
  // changes — one confirmation path, no double prompt (P07-03).
  const onQuestionChange = useCallback(
    (qid: number) => {
      nextUngradedRequestSeq.current += 1;
      setSearchParams({ question: String(qid) }, { replace: true });
    },
    [setSearchParams],
  );

  // Frame margin: the region fills at most this fraction of the pane.
  const FRAME_MARGIN = 0.85;

  // pdf.js can invoke onRenderSuccess through a callback captured before
  // the latest render committed, so rotation state read from the closure
  // may be stale. A ref always reflects the committed values.
  const frameGateRef = useRef({ rotation: 0, rotationReady: false });
  useEffect(() => {
    frameGateRef.current = { rotation, rotationReady };
  });

  const applyPendingFrame = useCallback(
    (w: number, h: number) => {
      const frame = pendingFrameRef.current;
      const vp = pdfViewportRef.current;
      const gate = frameGateRef.current;
      if (!frame || !vp || frame.page !== page) return;
      if (!gate.rotationReady) return; // wait for the saved rotation preference
      pendingFrameRef.current = null;
      // Regions are stored unrotated; w/h are the displayed (rotated)
      // page dims, so map the rect into the same space first.
      const [rx, ry, rw, rh] = rotateRegionRect(frame.rect, gate.rotation);
      // w/h are rendered px at the current zoom; divide out to get the
      // zoom-independent page size so the fit works at any zoom.
      const baseW = w / zoom;
      const baseH = h / zoom;
      if (!(rw > 0) || !(rh > 0) || baseW <= 0 || baseH <= 0) return;
      const fit = Math.min(
        vp.clientWidth / (rw * baseW),
        vp.clientHeight / (rh * baseH),
      );
      const z = Math.min(
        PDF_MAX_ZOOM,
        Math.max(PDF_MIN_ZOOM, fit * FRAME_MARGIN),
      );
      setZoom(z);
      setPan({
        x: vp.clientWidth / 2 - (rx + rw / 2) * baseW * z,
        y: vp.clientHeight / 2 - (ry + rh / 2) * baseH * z,
      });
    },
    [page, zoom],
  );

  const onPageSize = useCallback(
    (w: number, h: number) => {
      pageSizeRef.current = { w, h, page };
      applyPendingFrame(w, h);
    },
    [page, applyPendingFrame],
  );

  // The rotation preference can resolve after the target page has
  // already rendered; onPageSize then returned early and no further
  // render event is coming. Re-apply the pending frame once the
  // preference is known, using the size recorded for the current page.
  useEffect(() => {
    if (!rotationReady) return;
    const size = pageSizeRef.current;
    if (size && size.page === page) applyPendingFrame(size.w, size.h);
  }, [rotationReady, page, applyPendingFrame]);

  useEffect(() => {
    if (!courseId || !aid || !vid || questionId === null) return undefined;
    const renew = () => {
      void acquireGradingClaim(courseId, aid, vid, questionId).catch(() => undefined);
    };
    renew();
    const interval = window.setInterval(renew, 60_000);
    return () => window.clearInterval(interval);
  }, [courseId, aid, vid, questionId]);

  // --- Submission/question/page navigation + keyboard map (P07-04) ---

  const queueVersions = useMemo(() => queue?.versions ?? [], [queue]);
  const queueIndex = queueVersions.findIndex((v) => v.version_id === vid);
  const prevQueueVersion = queueIndex > 0 ? queueVersions[queueIndex - 1] : null;
  const nextQueueVersion =
    queueIndex >= 0 && queueIndex < queueVersions.length - 1
      ? queueVersions[queueIndex + 1]
      : null;

  const goToVersion = useCallback(
    (versionId: number, label?: string) => {
      nextUngradedRequestSeq.current += 1;
      if (label) {
        pendingAnnounceRef.current = {
          label,
          versionId,
          ...(questionId !== null ? { questionId } : {}),
        };
      }
      navigate(
        sharedGradingPath(courseId ?? "", aid, routeKind, `grading/${versionId}`) +
          (questionId !== null ? `?question=${questionId}` : ""),
      );
    },
    [navigate, courseId, aid, routeKind, questionId],
  );

  const stepQuestion = useCallback(
    (delta: 1 | -1) => {
      if (questionId === null || leafQuestions.length === 0) return;
      // Skip questions not applicable to this student's exam version.
      const applicableIds = workspace?.applicable_question_ids;
      const isApplicable = (id: number) =>
        applicableIds == null || applicableIds.includes(id);
      let idx = leafQuestions.findIndex((q) => q.id === questionId);
      for (let step = 0; step < leafQuestions.length; step += 1) {
        idx += delta;
        if (idx < 0 || idx >= leafQuestions.length) return;
        const next = leafQuestions[idx];
        if (next && next.id !== questionId && isApplicable(next.id)) {
          pendingAnnounceRef.current = { label: `Question: ${next.title}`, questionId: next.id };
          onQuestionChange(next.id);
          return;
        }
      }
    },
    [questionId, leafQuestions, onQuestionChange, workspace],
  );

  // Announce a pending navigation once the URL reflects the destination.
  useEffect(() => {
    const p = pendingAnnounceRef.current;
    if (!p) return;
    if (p.versionId !== undefined && p.versionId !== vid) return;
    if (p.questionId !== undefined && p.questionId !== questionId) return;
    pendingAnnounceRef.current = null;
    announce(p.label);
  }, [vid, questionId, announce]);

  const goToNextUngraded = useCallback(() => {
    if (!courseId || !aid || questionId === null) return;
    const cellKey = `${vid}:${questionId}`;
    if (nextUngradedInFlightCellRef.current === cellKey) return;
    nextUngradedInFlightCellRef.current = cellKey;
    const seq = ++nextUngradedRequestSeq.current;
    const requestedCell = { versionId: vid, questionId };
    setNextNotice(null);
    void getNextUngraded(courseId, aid, questionId, vid)
      .then((target) => {
        const currentCell = currentGradingCellRef.current;
        if (
          seq !== nextUngradedRequestSeq.current ||
          currentCell?.versionId !== requestedCell.versionId ||
          currentCell.questionId !== requestedCell.questionId
        ) {
          return;
        }
        if (
          !target.exhausted &&
          target.version_id !== undefined &&
          target.question_id !== undefined &&
          target.student_name !== undefined
        ) {
          goToVersion(target.version_id, `Next ungraded: ${target.student_name}`);
          return;
        }
        const claimed = target.claimed_ungraded_count ?? 0;
        if (claimed > 0) {
          setNextNotice({
            versionId: vid,
            questionId,
            text: `No unclaimed ungraded work remains for this question. ${claimed} ungraded ${
              claimed === 1 ? "cell is" : "cells are"
            } currently claimed by other graders.`,
          });
          return;
        }
        navigate(sharedGradingPath(courseId, aid, routeKind, "grading-matrix"));
      })
      .catch((e) => {
        if (seq !== nextUngradedRequestSeq.current) return;
        setActionError(errorMessage(e, "Failed to find the next ungraded submission."));
      })
      .finally(() => {
        if (nextUngradedInFlightCellRef.current === cellKey) {
          nextUngradedInFlightCellRef.current = null;
        }
      });
  }, [courseId, aid, routeKind, questionId, vid, goToVersion, navigate]);

  // Page size independent of zoom (rendered px ÷ current zoom), used
  // by both Full page and first-visit page navigation.
  const basePageSize = useCallback(() => {
    const size = pageSizeRef.current;
    if (!size || size.w <= 0 || size.h <= 0) return null;
    return { w: size.w / zoom, h: size.h / zoom };
  }, [zoom]);

  // Zoom that fits the whole page inside the PDF viewport (95% for a
  // small margin), clamped to the zoom limits.
  const fitZoomFor = useCallback((base: { w: number; h: number }) => {
    const vp = pdfViewportRef.current;
    if (!vp) return 1;
    const fit =
      Math.min(vp.clientWidth / base.w, vp.clientHeight / base.h) * 0.95;
    return Math.min(
      PDF_MAX_ZOOM,
      Math.max(PDF_MIN_ZOOM, Math.round(fit * 100) / 100),
    );
  }, []);

  const goToPage = useCallback(
    (next: number) => {
      if (next === page || next < 1) return;
      // Record the departing view as the page-space fraction at the
      // viewport centre (same anchor math as Save view) so it restores
      // correctly even if pages have different dimensions.
      const vp = pdfViewportRef.current;
      const size = pageSizeRef.current;
      let anchorX = 0.5;
      let anchorY = 0.5;
      if (vp && size && size.page === page && size.w > 0 && size.h > 0) {
        anchorX = Math.min(1, Math.max(0, (vp.clientWidth / 2 - pan.x) / size.w));
        anchorY = Math.min(1, Math.max(0, (vp.clientHeight / 2 - pan.y) / size.h));
      }
      pageViewRef.current.set(page, {
        zoom: displayedZoomRef.current,
        anchorX,
        anchorY,
      });
      const remembered = pageViewRef.current.get(next);
      // Unvisited pages open fitted to the viewport (same zoom Full
      // page computes) rather than at 100%, which overflows smaller
      // screens. The 0.5/0.5 restore anchor centres the page; packet
      // pages share dimensions so the departing page's size is a valid
      // fit estimate.
      const base = remembered ? null : basePageSize();
      setZoom(remembered?.zoom ?? (base ? fitZoomFor(base) : 1));
      setRestoreAnchor(
        remembered
          ? { x: remembered.anchorX, y: remembered.anchorY }
          : { x: 0.5, y: 0.5 },
      );
      setPage(next);
    },
    [page, pan, basePageSize, fitZoomFor],
  );

  const stepPage = useCallback(
    (delta: 1 | -1) => {
      const max = numPages ?? Number.MAX_SAFE_INTEGER;
      const next = Math.min(Math.max(1, page + delta), max);
      if (next !== page) {
        goToPage(next);
        announce(`Page ${next}`);
      }
    },
    [page, numPages, goToPage, announce],
  );

  // WCAG 2.1.4 turn-off: the user's keyboard-shortcut preference (Settings)
  // governs the bare character keys below (z, comma, period, ?); arrows and
  // PageUp/PageDown are non-printable and outside 2.1.4 scope.
  const characterShortcutsEnabled = useCharacterShortcutsEnabled();
  const shortcutsActive =
    blocker.state !== "blocked" &&
    !helpOpen &&
    !selectionsOpen &&
    workspace !== null;

  useEffect(() => {
    if (!shortcutsActive) return;
    const onKey = (e: KeyboardEvent) => {
      if (isShortcutOwnedByTarget(e.target)) return;
      // Inside the transcript scroll region (or any other A11Y-20
      // region) arrow/page keys scroll the region — they must not
      // trigger the workspace's page/submission stepping.
      if (isInsideScrollRegion(e.target)) return;
      // "?" inherently requires Shift on US layouts, so it is handled
      // before the modified-key guard; Ctrl/Meta/Alt still suppress it.
      if (e.key === "?") {
        if (characterShortcutsEnabled && !e.ctrlKey && !e.metaKey && !e.altKey) {
          e.preventDefault();
          setHelpOpen(true);
        }
        return;
      }
      if (isModifiedKeyEvent(e)) return;
      switch (e.key) {
        case "ArrowLeft":
          if (prevQueueVersion) {
            e.preventDefault();
            goToVersion(prevQueueVersion.version_id, `Previous submission: ${prevQueueVersion.student_name}`);
          }
          return;
        case "ArrowRight":
          if (nextQueueVersion) {
            e.preventDefault();
            goToVersion(nextQueueVersion.version_id, `Next submission: ${nextQueueVersion.student_name}`);
          }
          return;
        case "PageUp":
          e.preventDefault();
          stepPage(-1);
          return;
        case "PageDown":
          e.preventDefault();
          stepPage(1);
          return;
        case "z":
          if (characterShortcutsEnabled && !e.repeat) goToNextUngraded();
          return;
        case ",":
          if (characterShortcutsEnabled) stepQuestion(-1);
          return;
        case ".":
          if (characterShortcutsEnabled) stepQuestion(1);
          return;
        default:
          return;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [
    shortcutsActive,
    characterShortcutsEnabled,
    prevQueueVersion,
    nextQueueVersion,
    goToVersion,
    stepPage,
    goToNextUngraded,
    stepQuestion,
  ]);

  const onAnchorConsumed = useCallback(() => setRestoreAnchor(null), []);

  const currentFile = useMemo(
    () => workspace?.files.find((f) => f.id === fileId) ?? null,
    [workspace, fileId],
  );

  // Packet-backed versions expose an ink-enhanced PDF variant of the
  // same packet scan (same page count/order, handwriting tinted dark
  // red). LMS-imported files have no packet and keep the plain URL.
  const pdfUrl = useMemo(() => {
    if (fileId === null || !courseId) return null;
    const packetId = workspace?.packet_id ?? null;
    if (
      ink === "enhance" &&
      packetId !== null &&
      currentFile?.page_count === workspace?.packet_page_count
    ) {
      return examPacketFileUrl(courseId, aid, packetId, "enhance");
    }
    return fileUrl(courseId, fileId);
  }, [workspace, ink, fileId, currentFile, courseId, aid]);

  // If the ink-enhanced PDF fails to load (e.g. the server-side
  // enhancer errors), fall back to the plain file URL and flip the
  // toggle back to "original" so it doesn't claim enhancement is on.
  // The grader keeps working; toggling again retries the variant.
  const handlePdfLoadError = () => {
    if (ink !== "enhance") return;
    setInk("");
    setActionError(
      "Ink enhancement is unavailable for this packet; showing the original scan.",
    );
  };

  const selectableFiles = useMemo(
    () => workspace?.files.filter((f) => f.status === "imported") ?? [],
    [workspace],
  );

  // Region outlines for the current question on the displayed page.
  // question_regions is only populated for packet-backed versions, so
  // LMS-imported PDFs get none. Regions are stored in unrotated page
  // space; PdfPane maps them into the rotated view.
  const regionRects = useMemo(() => {
    if (questionId === null) return undefined;
    const regions = workspace?.question_regions?.[String(questionId)] ?? [];
    const rects = regions
      .filter((r) => r.page + 1 === page)
      .map((r) => r.rect as [number, number, number, number]);
    return rects.length > 0 ? rects : undefined;
  }, [workspace, questionId, page]);

  const rotate = useCallback(() => {
    if (!courseId || !aid || fileId === null || !rotationReady) return;
    const next = ((rotation + 90) % 360) as 0 | 90 | 180 | 270;
    setRotation(next);
    saveFileRotation(courseId, aid, fileId, next).catch((e) => {
      setActionError(errorMessage(e, "Could not save the rotation preference."));
      setRotation(rotation);
    });
  }, [courseId, aid, fileId, rotation, rotationReady]);

  const hasQuestionRegion =
    questionId !== null &&
    (workspace?.question_regions?.[String(questionId)]?.length ?? 0) > 0;

  // Re-frame the current question's first marked region — the same
  // pending-frame path used when no saved view exists, so rotation and
  // zoom rules stay identical.
  const frameQuestionRegion = useCallback(() => {
    if (questionId === null) return;
    const region = workspace?.question_regions?.[String(questionId)]?.[0];
    if (!region) return;
    const target = region.page + 1; // template pages are 0-based
    pendingFrameRef.current = {
      page: target,
      rect: region.rect as [number, number, number, number],
    };
    const size = pageSizeRef.current;
    if (page === target && size && size.page === target) {
      // Already on the rendered target page — no new render event is
      // coming, so apply the frame directly.
      applyPendingFrame(size.w, size.h);
    } else {
      setPage(target);
    }
  }, [workspace, questionId, page, applyPendingFrame]);

  // Full page: scale so the whole page fits inside the PDF viewport,
  // centred.
  const fitPage = useCallback(() => {
    const vp = pdfViewportRef.current;
    const base = basePageSize();
    if (!vp || !base) {
      setZoom(1);
      return;
    }
    const z = fitZoomFor(base);
    setZoom(z);
    setPan({
      x: vp.clientWidth / 2 - (base.w * z) / 2,
      y: vp.clientHeight / 2 - (base.h * z) / 2,
    });
  }, [basePageSize, fitZoomFor]);

  const saveView = useCallback(async () => {
    if (!courseId || !aid || !vid || questionId === null || fileId === null) return;
    // Normalized anchor: page-space fraction currently at viewport center.
    let anchorX = 0.5;
    let anchorY = 0.5;
    const vp = pdfViewportRef.current;
    const size = pageSizeRef.current;
    if (vp && size && size.w > 0 && size.h > 0) {
      anchorX = Math.min(1, Math.max(0, (vp.clientWidth / 2 - pan.x) / size.w));
      anchorY = Math.min(1, Math.max(0, (vp.clientHeight / 2 - pan.y) / size.h));
    }
    setSavedNote(null);
    setActionError(null);
    try {
      await saveViewerState(courseId, aid, vid, {
        question_id: questionId,
        file_id: fileId,
        page,
        zoom: displayedZoomRef.current.toFixed(2),
        anchor_x: anchorX.toFixed(4),
        anchor_y: anchorY.toFixed(4),
      });
      setSavedNote("View saved.");
    } catch (e) {
      setActionError(errorMessage(e, "Could not save the view."));
    }
  }, [courseId, aid, vid, questionId, fileId, page, pan]);

  const overallPct =
    progress?.percent_graded == null ? null : Number(progress.percent_graded);
  const questionProgress =
    questionId === null
      ? undefined
      : progress?.per_question.find((q) => q.question_id === questionId);
  const questionPct =
    questionProgress && progress && progress.eligible_version_count > 0
      ? (questionProgress.graded / progress.eligible_version_count) * 100
      : null;
  const questionTitle = leafQuestions.find((q) => q.id === questionId)?.title;
  const visibleRegradeRequest =
    regradeRequest !== null &&
    regradeRequestId !== null &&
    regradeRequest.id === regradeRequestId &&
    questionId !== null &&
    regradeRequest.question.id === questionId &&
    (regradeRequest.version.id === vid ||
      regradeRequest.target.version_id === vid)
      ? regradeRequest
      : null;

  if (loading) {
    return <LoadingState label="Loading grading workspace…" />;
  }
  if (error) {
    return <ErrorState detail={error} />;
  }
  if (!workspace || selectableFiles.length === 0) {
    return (
      <EmptyState
        title="No gradable files"
        description="This submission version has no imported PDF files to view."
      />
    );
  }

  return (
    <div className="flex min-h-0 flex-col gap-3 p-4 lg:h-[calc(100vh-4rem)]">
      <header className="flex flex-wrap items-center gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <h1 className="break-words text-lg font-semibold text-slate-900">
            Grading — {workspace.version.student_name}
          </h1>
          <HelpLink {...STAFF_HELP.gradingWorkspace} />
        </div>
        {workspace.version.attempt > 1 || workspace.version.superseded ? (
          <span className="text-sm text-slate-600">
            {workspace.version.attempt > 1
              ? `attempt ${workspace.version.attempt}`
              : ""}
            {workspace.version.superseded ? " (superseded)" : ""}
          </span>
        ) : null}
        {progress && (
          <span
            className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-600"
            title={`Refreshed ${formatLocalDateTime(progress.refreshed_at)}`}
          >
            <ProgressBar
              label="Overall"
              pct={overallPct}
              detail={`${progress.graded_count}/${progress.total_cells} cells graded`}
            />
            {questionProgress && questionTitle ? (
              <ProgressBar
                label={questionTitle}
                pct={questionPct}
                detail={`${questionProgress.graded}/${progress.eligible_version_count} submissions graded`}
              />
            ) : null}
            <span className="text-slate-600">
              updated {formatLocalDateTime(progress.refreshed_at)}
              {progressError ? " · may be stale" : ""}
            </span>
          </span>
        )}
        {progressError && (
          <span className="flex items-center gap-1 text-xs text-amber-700">
            {progress
              ? "Progress could not be refreshed."
              : "Progress unavailable."}
            <Button variant="secondary" size="xs" className="px-1.5 border-amber-300 text-amber-800 hover:bg-amber-50"
              onClick={refreshProgress}
            >
              Retry
            </Button>
          </span>
        )}
        {queueVersions.length > 0 && queueIndex >= 0 && (
          <nav aria-label="Submission navigation" className="flex flex-wrap items-center gap-1">
            <Button variant="secondary" size="sm" className="px-2"
              onClick={() =>
                prevQueueVersion &&
                goToVersion(prevQueueVersion.version_id, `Previous submission: ${prevQueueVersion.student_name}`)
              }
              disabled={!prevQueueVersion}
              aria-label="Previous submission"
              title="Previous submission (←)"
            >
              ←
            </Button>
            <span className="text-xs text-slate-600">
              {queueIndex + 1} / {queueVersions.length}
            </span>
            <Button variant="secondary" size="sm" className="px-2"
              onClick={() =>
                nextQueueVersion &&
                goToVersion(nextQueueVersion.version_id, `Next submission: ${nextQueueVersion.student_name}`)
              }
              disabled={!nextQueueVersion}
              aria-label="Next submission"
              title="Next submission (→)"
            >
              →
            </Button>
            <Button
              variant="secondary"
              size="xs"
              type="button"
              onClick={goToNextUngraded}
              aria-label="Next ungraded submission"
              title="Next ungraded submission (z)"
            >
              Next ungraded
            </Button>
          </nav>
        )}
        <GradingShortcutHelpButton onOpen={() => setHelpOpen(true)} />
        {questionId !== null && supportsAnswerGroups ? (
          <span className="ml-auto flex min-w-0 flex-wrap gap-4">
            <InlineRouterLink
              to={`${sharedGradingPath(courseId ?? "", aid, routeKind, "answer-groups")}?question=${questionId}`}
              className="text-sm"
            >
              Answer groups
            </InlineRouterLink>
          </span>
        ) : null}
      </header>

      {/* Screen-reader announcements for shortcut actions (P07-04). */}
      <div aria-live="polite" className="sr-only">
        <span key={announcement.n}>{announcement.text}</span>
      </div>

      {/* Per-leaf status strip (P07-03): graded/none per question. */}
      <div
        className="flex flex-wrap items-center gap-1.5"
        role="group"
        aria-label="Per-question grading status"
      >
        {leafQuestions.map((q) => {
          const status =
            workspace.results.find((r) => r.question_id === q.id)?.status ?? null;
          // Questions absent from this student's exam version are not
          // gradable (ADR 0058) — shown as N/A, never as work owed.
          const applicable =
            workspace.applicable_question_ids === null ||
            workspace.applicable_question_ids === undefined ||
            workspace.applicable_question_ids.includes(q.id);
          if (!applicable) {
            return (
              <span
                key={q.id}
                className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs font-medium text-slate-600"
                title="Not on this student's exam version"
              >
                {q.title}: N/A
                <span className="ml-1 font-normal">
                  (not on this student&apos;s exam version)
                </span>
              </span>
            );
          }
          const cls =
            status === "graded"
              ? "border-emerald-300 bg-emerald-50 text-emerald-800"
              : "border-slate-200 bg-white text-slate-600";
          return (
            <button
              key={q.id}
              type="button"
              onClick={() => onQuestionChange(q.id)}
              aria-pressed={q.id === questionId}
              className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${cls} ${
                q.id === questionId ? "ring-2 ring-sky-500" : ""
              } hover:opacity-80 focus-visible:outline-2 focus-visible:outline-sky-600`}
            >
              {q.title}: {status === "graded" ? "Graded" : "—"}
            </button>
          );
        })}
      </div>

      {visibleRegradeRequest ? (
        <RegradeRequestContext
          request={visibleRegradeRequest}
          itemLabel={questionTitle ?? visibleRegradeRequest.question.title}
          timeZone={timeZone}
        >
          <div className="mt-3 text-sm text-slate-700">
            <p>
              {visibleRegradeRequest.target.result_id !== null
                ? `Current score ${visibleRegradeRequest.target.score ?? "—"} · result revision ${visibleRegradeRequest.target.revision ?? "—"}`
                : "No grading result on the current attempt yet."}
              {visibleRegradeRequest.target.last_grader_email
                ? ` · last graded by ${visibleRegradeRequest.target.last_grader_email}`
                : ""}
            </p>
            {visibleRegradeRequest.superseded &&
            visibleRegradeRequest.target.version_id !== null &&
            visibleRegradeRequest.target.version_id !== vid ? (
              <InlineRouterLink
                to={`${sharedGradingPath(courseId ?? "", aid, routeKind, `grading/${visibleRegradeRequest.target.version_id}`)}?question=${visibleRegradeRequest.question.id}&regrade_request=${visibleRegradeRequest.id}`}
                className="mt-1 inline-block font-medium"
              >
                Open the current attempt
              </InlineRouterLink>
            ) : null}
            <div className="mt-3">
              <ExamRegradeResolveControls
                courseId={courseId!}
                assignmentId={aid}
                detail={visibleRegradeRequest}
                showResolutionNote={false}
                onResolved={(updated) => {
                  const gradeChanged =
                    updated.target.result_id !==
                      visibleRegradeRequest.target.result_id ||
                    updated.target.revision !==
                      visibleRegradeRequest.target.revision;
                  setRegradeRequest(updated);
                  refreshProgress();
                  if (gradeChanged) {
                    // An adjusted resolution re-saves the result as
                    // graded — keep the per-question status strip in sync.
                    setWorkspace((ws) =>
                      ws === null
                        ? ws
                        : {
                            ...ws,
                            results: ws.results.some(
                              (x) => x.question_id === updated.question.id,
                            )
                              ? ws.results.map((x) =>
                                  x.question_id === updated.question.id
                                    ? { ...x, status: "graded" }
                                    : x,
                                )
                              : [
                                  ...ws.results,
                                  {
                                    question_id: updated.question.id,
                                    status: "graded",
                                  },
                                ],
                          },
                    );
                    // Reload the controls only when they hold no
                    // unacknowledged edits — the reload replaces inputs
                    // with server state. Dirty editors keep their local
                    // state and surface the normal CAS conflict flow on
                    // their next save instead.
                    if (!controlsDirty) {
                      setControlsReloadKey((k) => k + 1);
                    }
                  }
                }}
                onStale={refreshRegradeRequest}
              />
            </div>
          </div>
        </RegradeRequestContext>
      ) : regradeRequestError ? (
        <InlineError>{regradeRequestError}</InlineError>
      ) : null}

      {actionError && (
        <InlineError panel>{actionError}</InlineError>
      )}
      <StatusText className="text-sm text-amber-800">
        {nextNotice?.versionId === vid && nextNotice.questionId === questionId
          ? nextNotice.text
          : null}
      </StatusText>

      <div className="flex min-h-0 flex-1 flex-col gap-3 lg:flex-row">
        {/* Left pane: PDF viewer. */}
        <section
          aria-label="Submission PDF"
          className="flex min-h-[24rem] min-w-0 flex-1 flex-col overflow-hidden rounded-lg border border-slate-200 bg-white lg:min-h-0"
        >
          {selectableFiles.length > 1 ? (
            <div className="flex flex-wrap items-center gap-2 border-b border-slate-200 px-3 py-2">
              <label className="text-sm text-slate-600">
                File{" "}
                <select
                  aria-label="Submission file"
                  value={fileId ?? ""}
                  onChange={(e) => {
                    const next = Number(e.target.value);
                    setFileId(next);
                    setPage(1);
                    setPan({ x: 0, y: 0 });
                    setNumPages(null);
                    pageViewRef.current.clear();
                  }}
                  className="rounded border border-slate-300 px-2 py-1 focus-visible:outline-2 focus-visible:outline-sky-600"
                >
                  {workspace.files.map((f) => (
                    <option key={f.id} value={f.id} disabled={f.status !== "imported"}>
                      {f.filename}
                      {f.page_count ? ` (${f.page_count}p)` : ""}
                      {f.status !== "imported" ? ` — ${f.status}` : ""}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          ) : null}
          <div className="min-h-0 flex-1">
            {fileId !== null && currentFile ? (
              <>
              <QuestionRegionDescription
                questionTitle={questionTitle ?? "Selected question"}
                regions={questionId === null
                  ? undefined
                  : workspace?.question_regions?.[String(questionId)] ?? []}
                rotation={rotation}
              />
              <PdfPane
                url={pdfUrl ?? ""}
                page={page}
                onPageChange={goToPage}
                zoom={zoom}
                onZoomChange={setZoom}
                onViewZoom={handleViewZoom}
                rotation={rotation}
                onRotate={rotate}
                onPageSize={onPageSize}
                pan={pan}
                onPanChange={setPan}
                restoreAnchor={restoreAnchor}
                onAnchorConsumed={onAnchorConsumed}
                numPages={numPages}
                onNumPages={setNumPages}
                onLoadError={handlePdfLoadError}
                onZoomQuestion={hasQuestionRegion ? frameQuestionRegion : undefined}
                rotateDisabled={!rotationReady}
                regionRects={regionRects}
                innerViewportRef={pdfViewportRef}
                toolbarActions={
                  <>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={frameQuestionRegion}
                      disabled={!hasQuestionRegion}
                      aria-keyshortcuts="0"
                    >
                      Zoom question
                    </Button>
                    <Button variant="secondary" size="sm" onClick={fitPage}>
                      Full page
                    </Button>
                  </>
                }
                toolbarEnd={
                  <>
                    {workspace.packet_id != null &&
                    currentFile?.page_count === workspace.packet_page_count ? (
                      <InkToggle value={ink} onChange={setInk} />
                    ) : null}
                    {questionId !== null ? (
                      <Button
                        variant="primary"
                        size="sm"
                        type="button"
                        onClick={() => void saveView()}
                      >
                        Save view
                      </Button>
                    ) : null}
                    {workspacePageSelections.length > 0 ? (
                      <Button
                        variant="secondary"
                        size="sm"
                        type="button"
                        onClick={() => setSelectionsOpen(true)}
                      >
                        Page selections
                      </Button>
                    ) : null}
                    {savedNote ? (
                      <span className="text-sm text-emerald-700">{savedNote}</span>
                    ) : null}
                  </>
                }
              />
            </>
            ) : null}
          </div>
          {fileId !== null && currentFile ? (
            <ScrollRegion
              label="Text transcript of the PDF"
              className="max-h-56 overflow-y-auto border-t border-slate-200 px-3 py-2"
            >
              <StaffFileTranscript
                courseId={courseId!}
                fileId={fileId}
                headingLevel="h2"
                lazy
              />
            </ScrollRegion>
          ) : null}
        </section>

        {/* Right pane: question selector (grading controls arrive in later P07 tasks). */}
        <aside
          aria-label="Questions"
          className="flex min-h-[16rem] w-full flex-col overflow-hidden rounded-lg border border-slate-200 bg-white lg:w-80 lg:min-h-0"
        >
          <div className="border-b border-slate-200 px-3 py-2">
            <div className="flex items-center justify-between">
              <label className="text-sm font-medium text-slate-700" htmlFor="question-select">
                Question
              </label>
              <span className="flex gap-1">
                <Button
                  variant="secondary"
                  size="xs"
                  type="button"
                  onClick={() => stepQuestion(-1)}
                  disabled={leafQuestions.length < 2}
                  aria-label="Previous question"
                  title="Previous question (,)"
                >
                  ‹
                </Button>
                <Button
                  variant="secondary"
                  size="xs"
                  type="button"
                  onClick={() => stepQuestion(1)}
                  disabled={leafQuestions.length < 2}
                  aria-label="Next question"
                  title="Next question (.)"
                >
                  ›
                </Button>
              </span>
            </div>
            <select
              id="question-select"
              value={questionId ?? ""}
              onChange={(e) => onQuestionChange(Number(e.target.value))}
              className="mt-1 w-full rounded border border-slate-300 px-2 py-1 focus-visible:outline-2 focus-visible:outline-sky-600"
            >
              {leafQuestions.map((q) => (
                <option key={q.id} value={q.id}>
                  {q.title}
                </option>
              ))}
            </select>
            {currentSelectionPages !== null ? (
              <p className="mt-1 text-xs text-slate-600">
                Selected pages:{" "}
                {currentSelectionPages.length === 0
                  ? "whole document"
                  : currentSelectionPages.map((p) => `p${p}`).join(", ")}
              </p>
            ) : null}
          </div>
          <div className="min-h-0 flex-1">
            {questionId !== null ? (
              <GradingControls
                courseId={courseId!}
                assignmentId={aid}
                versionId={vid}
                questionId={questionId}
                maxPoints={
                  leafQuestions.find((q) => q.id === questionId)?.points ?? null
                }
                timeZone={timeZone}
                onDirtyChange={setControlsDirty}
                registerFlush={registerFlush}
                reloadToken={controlsReloadKey}
                suppressShortcuts={
                  blocker.state === "blocked" || helpOpen || selectionsOpen
                }
                onSaved={(r) => {
                  refreshProgress();
                  setRegradeRequest((req) =>
                    req !== null &&
                    req.question.id === r.question_id &&
                    req.target.version_id === r.submission_version_id
                      ? {
                          ...req,
                          target: {
                            ...req.target,
                            result_id: r.id,
                            score: r.score,
                            revision: r.revision,
                            last_grader_email: r.last_grader_email,
                          },
                        }
                      : req,
                  );
                  setWorkspace((ws) =>
                    ws === null
                      ? ws
                      : {
                          ...ws,
                          results: ws.results.some(
                            (x) => x.question_id === r.question_id,
                          )
                            ? ws.results.map((x) =>
                                x.question_id === r.question_id
                                  ? { ...x, status: r.status }
                                  : x,
                              )
                            : [
                                ...ws.results,
                                { question_id: r.question_id, status: r.status },
                              ],
                        },
                  );
                }}
              />
            ) : (
              <p className="p-3 text-sm text-slate-600">
                No leaf questions are defined for this assignment yet.
              </p>
            )}
          </div>
        </aside>
      </div>

      {/* Page-selection override dialog (P23-01, ADR 0074). */}
      {selectionsOpen && workspace !== null && (
        <ModalDialog
          ariaLabelledBy="selections-dialog-title"
          className="max-h-[85vh] w-full max-w-2xl p-5 shadow-lg"
          onClose={() => setSelectionsOpen(false)}
        >
          <h2 id="selections-dialog-title" className="text-base font-semibold text-slate-900">
            Question page selections
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            The pages the student marked for each question on this
            attempt. Override any of them — every change is audited.
          </p>
          <div className="mt-4">
            <PageSelectionsEditor
              items={workspacePageSelections}
              pageCount={selectionsPageCount}
              editable
              onSave={async (questionIdToSave, pages) => {
                const resp = await putGradingVersionSelection(
                  courseId!,
                  aid,
                  vid,
                  questionIdToSave,
                  pages,
                );
                setWorkspace((ws) =>
                  ws === null
                    ? ws
                    : {
                        ...ws,
                        // Merge only the saved question: concurrent
                        // picker saves return full snapshots, and an
                        // older response must not regress a newer one.
                        page_selections: ws.page_selections.map((item) => {
                          if (item.question_id !== questionIdToSave) return item;
                          return (
                            resp.selections.find(
                              (s) => s.question_id === questionIdToSave,
                            ) ?? item
                          );
                        }),
                      },
                );
                return resp.selections;
              }}
            />
          </div>
          <div className="mt-4 flex justify-end">
            <Button variant="primary" size="md" className="px-4"
              onClick={() => setSelectionsOpen(false)}
            >
              Close
            </Button>
          </div>
        </ModalDialog>
      )}

      {/* Keyboard shortcut help (P07-04). */}
      <GradingShortcutHelpDialog
        open={helpOpen}
        onClose={() => setHelpOpen(false)}
        entries={[
          { keys: "← / →", description: "Previous / next submission" },
          { keys: "PageUp / PageDown", description: "Previous / next PDF page" },
          { keys: "z", description: "Next ungraded submission", characterKey: true },
          { keys: ", / .", description: "Previous / next question", characterKey: true },
          { keys: "1–9", description: "Toggle rubric item", characterKey: true },
          {
            keys: "Viewer: ← ↑ → ↓",
            description:
              "Pan the page while the PDF viewer is focused (Shift for larger steps)",
          },
          {
            keys: "Viewer: PageUp / PageDown",
            description:
              "Pan vertically while the viewer is focused (otherwise they change the PDF page)",
          },
          {
            keys: "Viewer: + / − / Home",
            description:
              "Zoom in / out / reset the view position while the viewer is focused",
          },
          { keys: "?", description: "This help", characterKey: true },
        ]}
      />

      {/* Navigation guard: flush or explicitly abandon unsaved edits. */}
      {blocker.state === "blocked" && (
        <ModalDialog
          ariaLabelledBy="unsaved-nav-title"
          className="w-full max-w-sm p-5 shadow-lg"
          onClose={() => {
            pendingAnnounceRef.current = null;
            blocker.reset?.();
          }}
        >
          <h2 id="unsaved-nav-title" className="text-base font-semibold text-slate-900">
            Unsaved grading changes
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            You have edits that haven't been saved yet. Save them before
            leaving, or leave without saving.
          </p>
          {navError && (
            <InlineError className="mt-2">{navError}</InlineError>
          )}
          <div className="mt-4 flex flex-col gap-2">
            <Button
              variant="primary"
              size="md"
              type="button"
              onClick={() => {
                void (async () => {
                  setNavError(null);
                  const ok = (await flushRef.current?.()) ?? true;
                  if (ok) {
                    blocker.proceed();
                  } else {
                    setNavError("Save failed — try again or leave without saving.");
                  }
                })();
              }}
            >
              Save &amp; leave
            </Button>
            <Button
              variant="secondary"
              size="md"
              type="button"
              onClick={() => blocker.proceed()}
            >
              Leave without saving
            </Button>
            <Button
              variant="subtle"
              size="md"
              type="button"
              onClick={() => {
                pendingAnnounceRef.current = null;
                blocker.reset();
              }}
            >
              Stay
            </Button>
          </div>
        </ModalDialog>
      )}
    </div>
  );
}

export default GradingPage;
