import { describe, expect, it } from "vitest";

import {
  evaluateSubmissionAvailability,
  pdfSubmissionAvailability,
  projectSubmissionAvailability,
  quizSubmissionAvailability,
  submissionAvailabilityLabel,
} from "./submissionAvailability";

const NOW = Date.parse("2026-06-15T12:00:00Z");
const BEFORE = "2026-06-15T11:00:00Z";
const AFTER = "2026-06-15T13:00:00Z";

describe("evaluateSubmissionAvailability", () => {
  it("is open inside the window", () => {
    expect(
      evaluateSubmissionAvailability({
        now: NOW,
        opensAt: BEFORE,
        acceptanceDeadline: AFTER,
      }),
    ).toEqual({ state: "open", canSubmit: true });
  });

  it("treats the deadline boundary as still open", () => {
    expect(
      evaluateSubmissionAvailability({
        now: NOW,
        acceptanceDeadline: "2026-06-15T12:00:00Z",
      }).state,
    ).toBe("open");
  });

  it("orders terminal, window, attempt, and cooldown states", () => {
    const base = {
      now: NOW,
      opensAt: AFTER,
      acceptanceDeadline: BEFORE,
      attemptsRemaining: 0,
      cooldownUntil: AFTER,
    };
    expect(evaluateSubmissionAvailability({ ...base, released: true }).state).toBe("released");
    expect(evaluateSubmissionAvailability({ ...base, excluded: true }).state).toBe("excluded");
    expect(evaluateSubmissionAvailability({ ...base, published: false }).state).toBe("unavailable");
    expect(evaluateSubmissionAvailability(base).state).toBe("upcoming");
    expect(
      evaluateSubmissionAvailability({ ...base, opensAt: BEFORE }).state,
    ).toBe("closed");
    expect(
      evaluateSubmissionAvailability({ ...base, opensAt: BEFORE, acceptanceDeadline: AFTER }).state,
    ).toBe("attempts_exhausted");
    expect(
      evaluateSubmissionAvailability({
        ...base,
        opensAt: BEFORE,
        acceptanceDeadline: AFTER,
        attemptsRemaining: 1,
      }).state,
    ).toBe("cooldown");
  });
});

describe("projectSubmissionAvailability", () => {
  const project = {
    published: true,
    state: "published",
    grade_released: false,
    open_at: BEFORE,
    due_at: AFTER,
    late_acceptance_deadline: null,
    attempts_remaining: 2,
    attempt_limit: 3,
    cooldown_until: null,
    time_zone: "America/Chicago",
  } as const;

  it("reports exhausted attempts with the shared state and reason", () => {
    const availability = projectSubmissionAvailability(
      { ...project, attempts_remaining: 0 },
      NOW,
    );
    expect(availability.state).toBe("attempts_exhausted");
    expect(availability.canSubmit).toBe(false);
    expect(availability.reason).toBe("All 3 attempts have been used.");
  });

  it("reports cooldown separately from the open window", () => {
    const availability = projectSubmissionAvailability(
      { ...project, cooldown_until: AFTER },
      NOW,
    );
    expect(availability.state).toBe("cooldown");
    expect(availability.reason).toMatch(/^On cooldown — you can submit again after /);
  });
});

describe("pdfSubmissionAvailability", () => {
  const detail = {
    can_upload: false,
    grade_released: false,
    effective_open_at: AFTER,
    effective_due_at: "2026-06-16T12:00:00Z",
    late_acceptance_deadline: null,
    submission_detail: null,
    time_zone: "America/Chicago",
  };

  it("explains upcoming intake", () => {
    const availability = pdfSubmissionAvailability(detail, NOW);
    expect(availability.state).toBe("upcoming");
    expect(availability.reason).toMatch(/^Submissions open /);
  });

  it("does not freeze time transitions in the fetch-time can_upload snapshot", () => {
    const staleOpen = pdfSubmissionAvailability(
      {
        ...detail,
        can_upload: true,
        effective_open_at: BEFORE,
        effective_due_at: BEFORE,
        late_acceptance_deadline: null,
      },
      NOW,
    );
    expect(staleOpen.state).toBe("closed");

    const staleUpcoming = pdfSubmissionAvailability(
      { ...detail, can_upload: false, effective_open_at: BEFORE },
      NOW,
    );
    expect(staleUpcoming.state).toBe("open");
    expect(staleUpcoming.canSubmit).toBe(true);
  });
});

describe("quizSubmissionAvailability", () => {
  const quiz = {
    state: "published",
    grade_released: false,
    opens_at: BEFORE,
    due_at: AFTER,
    late_acceptance_deadline: null,
    time_zone: "America/Chicago",
  };

  it("is unavailable before the quiz opens", () => {
    const availability = quizSubmissionAvailability({ ...quiz, opens_at: AFTER }, NOW);
    expect(availability.state).toBe("upcoming");
    expect(availability.canSubmit).toBe(false);
    expect(availability.reason).toMatch(/^This quiz opens /);
  });

  it("uses the late acceptance deadline for closure", () => {
    const availability = quizSubmissionAvailability(
      { ...quiz, due_at: BEFORE, late_acceptance_deadline: AFTER },
      NOW,
    );
    expect(availability.state).toBe("open");
  });
});

describe("submissionAvailabilityLabel", () => {
  it("labels only unavailable states", () => {
    expect(submissionAvailabilityLabel({ state: "open", canSubmit: true })).toBeNull();
    expect(submissionAvailabilityLabel({ state: "cooldown", canSubmit: false })).toBe("On cooldown");
    expect(submissionAvailabilityLabel({ state: "attempts_exhausted", canSubmit: false })).toBe(
      "Attempts exhausted",
    );
  });
});
