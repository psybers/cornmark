import type {
  LearnerProject,
  LearnerQuizDetail,
} from "../api/client";
import { formatDateTimeInTimeZone } from "./timezone";

export type SubmissionAvailabilityState =
  | "upcoming"
  | "open"
  | "closed"
  | "attempts_exhausted"
  | "cooldown"
  | "released"
  | "excluded"
  | "unavailable";

export interface SubmissionAvailabilityInput {
  now: number;
  opensAt?: string | null;
  acceptanceDeadline?: string | null;
  released?: boolean;
  excluded?: boolean;
  published?: boolean;
  attemptsRemaining?: number | null;
  cooldownUntil?: string | null;
}

export interface SubmissionAvailability {
  state: SubmissionAvailabilityState;
  /** True only when the learner can submit/start work at ``now``. */
  canSubmit: boolean;
}

export interface DescribedSubmissionAvailability extends SubmissionAvailability {
  /** Learner-facing reason work is unavailable; null while it is open. */
  reason: string | null;
}

function timestamp(value: string | null | undefined): number | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/**
 * Shared learner submission availability model.
 *
 * The state precedence mirrors the server-side intake rules: release and
 * staff exclusion are terminal, publication/open/deadline define the
 * window, then attempt budget and cooldown decide whether an otherwise
 * open project accepts work right now. Deadline boundaries are inclusive
 * because the backend rejects only after the acceptance instant.
 */
export function evaluateSubmissionAvailability({
  now,
  opensAt = null,
  acceptanceDeadline = null,
  released = false,
  excluded = false,
  published = true,
  attemptsRemaining = null,
  cooldownUntil = null,
}: SubmissionAvailabilityInput): SubmissionAvailability {
  let state: SubmissionAvailabilityState;
  if (released) {
    state = "released";
  } else if (excluded) {
    state = "excluded";
  } else if (!published) {
    state = "unavailable";
  } else {
    const opensAtMs = timestamp(opensAt);
    const deadlineMs = timestamp(acceptanceDeadline);
    const cooldownMs = timestamp(cooldownUntil);
    if (opensAtMs !== null && opensAtMs > now) {
      state = "upcoming";
    } else if (deadlineMs !== null && deadlineMs < now) {
      state = "closed";
    } else if (attemptsRemaining === 0) {
      state = "attempts_exhausted";
    } else if (cooldownMs !== null && cooldownMs > now) {
      state = "cooldown";
    } else {
      state = "open";
    }
  }
  return { state, canSubmit: state === "open" };
}

function formatted(value: string | null | undefined, timeZone: string | null): string {
  return value ? formatDateTimeInTimeZone(value, timeZone) : "";
}

function deadlineReason(
  acceptanceDeadline: string | null | undefined,
  timeZone: string | null,
): string {
  return acceptanceDeadline
    ? `The submission deadline passed on ${formatted(acceptanceDeadline, timeZone)}.`
    : "The submission deadline has passed.";
}

type PdfAvailabilityShape = {
  can_upload: boolean;
  grade_released: boolean;
  effective_open_at: string | null;
  effective_due_at: string | null;
  late_acceptance_deadline: string | null;
  time_zone: string | null;
  submission?: unknown;
  submission_detail?: unknown;
};

/** Availability for a direct-upload PDF assignment. */
export function pdfSubmissionAvailability(
  pdf: PdfAvailabilityShape,
  now: number,
): DescribedSubmissionAvailability {
  const detail = pdf.submission_detail ?? pdf.submission;
  const excluded =
    detail !== null &&
    typeof detail === "object" &&
    (detail as { state?: unknown }).state === "excluded";
  const acceptanceDeadline = pdf.late_acceptance_deadline ?? pdf.effective_due_at;
  const inferred = evaluateSubmissionAvailability({
    now,
    opensAt: pdf.effective_open_at,
    acceptanceDeadline,
    released: pdf.grade_released,
    excluded,
  });
  // ``can_upload`` is a fetch-time snapshot. It can corroborate an otherwise
  // unexplained closed intake, but it must not freeze time-derived upcoming,
  // open, or closed states while a learner remains on the page.
  const state: SubmissionAvailabilityState =
    inferred.state === "open"
      ? pdf.can_upload || pdf.effective_open_at || acceptanceDeadline
        ? "open"
        : "unavailable"
      : inferred.state;
  const timeZone = pdf.time_zone ?? null;
  let reason: string | null = null;
  if (state === "released") {
    reason = "Grades have been released; submissions are closed.";
  } else if (state === "excluded") {
    reason = "This submission was excluded by the course staff.";
  } else if (state === "upcoming") {
    reason = `Submissions open ${formatted(pdf.effective_open_at, timeZone)}.`;
  } else if (state === "closed") {
    reason = inferred.state === "closed"
      ? deadlineReason(acceptanceDeadline, timeZone)
      : "Uploads are currently closed.";
  } else if (state !== "open") {
    reason = "Uploads are currently closed.";
  }
  return { state, canSubmit: state === "open", reason };
}

/** Availability for a code project. */
export function projectSubmissionAvailability(
  project: Pick<
    LearnerProject,
    | "published"
    | "state"
    | "grade_released"
    | "open_at"
    | "due_at"
    | "late_acceptance_deadline"
    | "attempts_remaining"
    | "attempt_limit"
    | "cooldown_until"
    | "time_zone"
  >,
  now: number,
): DescribedSubmissionAvailability {
  const acceptanceDeadline = project.late_acceptance_deadline ?? project.due_at;
  const availability = evaluateSubmissionAvailability({
    now,
    opensAt: project.open_at,
    acceptanceDeadline,
    released: project.grade_released,
    published: project.published && project.state === "published",
    attemptsRemaining: project.attempts_remaining,
    cooldownUntil: project.cooldown_until,
  });
  const timeZone = project.time_zone ?? null;
  let reason: string | null = null;
  if (availability.state === "released") {
    reason = "Grades have been released; submissions are closed.";
  } else if (availability.state === "unavailable") {
    reason = "This project is not currently accepting submissions.";
  } else if (availability.state === "upcoming") {
    reason = `Submissions open ${formatted(project.open_at, timeZone)}.`;
  } else if (availability.state === "closed") {
    reason = deadlineReason(acceptanceDeadline, timeZone);
  } else if (availability.state === "attempts_exhausted") {
    reason = project.attempt_limit === 1
      ? "Your attempt has been used."
      : `All ${project.attempt_limit ?? ""} attempts have been used.`;
  } else if (availability.state === "cooldown") {
    reason = `On cooldown — you can submit again after ${formatted(project.cooldown_until, timeZone)}.`;
  }
  return { ...availability, reason };
}

type QuizAvailabilityShape = Pick<
  LearnerQuizDetail,
  | "state"
  | "grade_released"
  | "opens_at"
  | "due_at"
  | "late_acceptance_deadline"
  | "time_zone"
>;

/** Availability for starting a quiz attempt. */
export function quizSubmissionAvailability(
  quiz: QuizAvailabilityShape,
  now: number,
): DescribedSubmissionAvailability {
  const acceptanceDeadline = quiz.late_acceptance_deadline ?? quiz.due_at;
  const availability = evaluateSubmissionAvailability({
    now,
    opensAt: quiz.opens_at,
    acceptanceDeadline,
    released: quiz.grade_released,
    published: quiz.state === "published",
  });
  const timeZone = quiz.time_zone ?? null;
  let reason: string | null = null;
  if (availability.state === "released") {
    reason = "Grades have been released; this quiz can no longer be started.";
  } else if (availability.state === "unavailable") {
    reason = "This quiz is not currently accepting attempts.";
  } else if (availability.state === "upcoming") {
    reason = `This quiz opens ${formatted(quiz.opens_at, timeZone)}.`;
  } else if (availability.state === "closed") {
    reason = acceptanceDeadline
      ? `The deadline for this quiz passed on ${formatted(acceptanceDeadline, timeZone)}; it can no longer be started.`
      : "The deadline for this quiz has passed; it can no longer be started.";
  }
  return { ...availability, reason };
}

/** Compact coursework-list label for non-open availability states. */
export function submissionAvailabilityLabel(
  availability: SubmissionAvailability,
): string | null {
  switch (availability.state) {
    case "upcoming":
    case "open":
      return null;
    case "closed":
      return "Submissions closed";
    case "attempts_exhausted":
      return "Attempts exhausted";
    case "cooldown":
      return "On cooldown";
    case "released":
      return "Grades released";
    case "excluded":
      return "Submission excluded";
    case "unavailable":
      return "Submissions unavailable";
  }
}
