# ADR 0050: Multiple-choice answer grouping via option mark-regions

- Status: Accepted.
- Source: Product request (2026-11-26): MC grouping should find the
  checkbox/radio-style option boxes inside the marked question region
  on the blank template, then determine per student answer which
  sub-region carries a mark — no OCR on MC answers — with an
  instructor-editable region list and re-run.
- Affected phases: Phase 12/13 answer grouping (contract §2, §4, §8);
  grouping pipeline `grouping-v2`.
- Supersedes: None.
- Superseded by: None.

## Context and problem

Phase 12 implemented multiple choice by running OCR on the answer
crop and resolving recognized text to the configured option set
(`compare.resolve_choice_set`). That path depends on the recognizer
reading a handwritten or printed letter/number correctly, inherits the
held-out precision caveat of ADR 0040, and cannot represent the
checkbox/radio presentation the exam template actually uses. The
requirement is instead: detect the option boxes once on the template,
then per answer measure which sub-region contains a mark.

## Options considered

- **Mark-region coverage scoring (chosen).** Detect hollow
  square/circle outlines inside the question region on the blank
  template render; store the resulting normalized rects on the
  per-question grouping config (`AnswerQuestionConfig.option_regions`,
  one per option, reading order = `options` order); per student crop
  score each sub-region for student ink — red-tint coverage from the
  ink-enhanced variant, or excess dark coverage over the blank
  template render — and group by the marked option set (`mc:` key).
- **Keep OCR + add mark detection as fallback.** Rejected for now:
  the user directed marks-only for MC; keeping the OCR path would
  leave two resolvers whose disagreements need adjudication rules.
  Written letter/number MC answers remain a documented gap — such
  responses will read as `unreadable`/`no_option_marked`, not wrong.
- **Detect regions per student scan.** Rejected: detection belongs to
  the immutable template, not to each noisy scan; per-scan detection
  would make the comparison key unstable across students.
- **Store regions on the template revision.** Rejected: template
  revisions are immutable exam artifacts; option regions are grouping
  configuration, already CAS-versioned and staleness-pinned by
  `AnswerQuestionConfig`. Regions live with the config they serve.

## Decision

- `apps/grouping/marks_core.py` (pure numpy/PIL, run in
  `marks_sandbox` under the same RSS/CPU/wall-clock bounds as the
  render/OCR sandboxes) provides `detect_option_regions` (connected
  components filtered to ring-like, text-size-excluded hollow
  squares/circles, returned in reading order) and `measure_marks`
  (per-rect ink score = max of ink-tint coverage and dark-coverage
  excess over the template baseline, with the sub-rect inset to
  suppress alignment fringe).
- `AnswerQuestionConfig.option_regions` stores
  `[{"rect": [x, y, w, h]}]` normalized within the marked question
  region; validation requires region count == option count for MC and
  rejects regions for other kinds. Detection is a suggestion only —
  instructors review/move/resize/add/remove via the config API and UI,
  then re-run; config edits mark runs stale as before.
- `_evaluate_answer` branches on `answer_kind == multiple_choice`
  after blank assessment (ink coverage, unchanged) and resolves via
  mark scores — `recognize_crops` is never invoked for MC. Zero marked
  options → `unreadable/no_option_marked`; multiple marks on a
  single-choice question → `unreadable/multiple_marks` (evidence for
  the reviewer); `allow_multiple` yields the sorted option-set key.
  Missing/mismatched regions → `unsupported`.
- New endpoints: `GET …/region-preview/` (the blank template region
  PNG backing the editor — template content only) and
  `POST …/detect-option-regions/` (suggestions, nothing persisted).
- `GROUPING_PIPELINE_VERSION` bumps to `grouping-v2`; pins record
  `option_regions`, and staleness treats them like other config.

## Rationale

Mark coverage needs no recognition model, is robust to handwriting
style, and matches how MC exams are actually printed. Reusing the
ink-enhancement and template-alignment machinery already built for
identity/answer crops keeps the privacy boundary identical: only the
marked question region of confirmed packets is read, crops stay under
the same private-storage protections, and the template preview never
touches student data.

## Consequences and tradeoffs

- MC answers written as letters/numbers (no marked box) now read
  `unreadable` instead of resolving via OCR — an accepted narrowing;
  contract §2 is amended to record mark-regions as the MC path.
- Detection is heuristic (size/aspect/ring-fill thresholds at ~150
  dpi renders); unusual box styles or very small boxes may be missed —
  mitigated by the instructor editor and re-run flow. Detection
  precision on real templates remains to be benchmarked; the contract
  §11 held-out-precision caveat applies to mark measurement too.
- `MARK_SCORE_THRESHOLD` (0.06 inset coverage) is a first-cut constant;
  real-scan calibration may adjust it (bump `marks-v1`).
- Per-answer evidence stores the selected option text and max score as
  confidence; per-option score detail is not persisted (the crop image
  remains the source of truth).
- New private-storage objects: cached blank-template region PNGs
  (`answer-region/…`), same protections as answer crops.
