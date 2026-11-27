# ADR 0063: Course settings with LMS defaults and instructor overrides

- Status: Accepted (implemented).
- Source: User request — a course settings page after Roster in the
  course nav where instructors (not TAs) can override the course name,
  description, term (spring/summer/fall/winter), and year; the LMS
  (Canvas) provides the defaults and every page that displays this
  data uses the effective values.
- Affected phases: Course shell / LMS sync (P02–P04 area).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Course name/description were previously taken verbatim from the LMS at
sync time and stored on `Course`; there was no way to correct or
customize them inside CornMark, and Canvas exposes no structured term
or year on the course object — only the enrollment term's display name
(e.g. "Fall 2025"). Pages across the app (nav, overview, headers,
exports, emails) need one authoritative set of values.

## Options considered

- **Separate settings table keyed to course** — rejected as
  over-normalized: the values are four scalar fields on an entity that
  already exists; a join table adds a migration and query cost with no
  integrity benefit.
- **Override columns on `Course` plus cached LMS defaults** — chosen.
  `name_override`/`description_override`/`term_override`/`year_override`
  are NULL when unset; `lms_description`/`lms_term`/`lms_year` cache
  the provider-supplied defaults refreshed on each verified-instructor
  sync. Effective values are exposed as read-only model properties
  (`display_name`, `description`, `term`, `year`) so every consumer —
  serializers, services, templates — sees the same resolved values.
- **Parse the Canvas term name on the client** — rejected: Python owns
  authoritative rules; `parse_term_name()` maps provider labels
  ("Fall 2025", "autumn", etc.) to the `Term` choices and extracts the
  year by regex, keeping parsing testable in one place.

## Decision

- `Course` gains the four `*_override` fields, three `lms_*` cache
  fields, and a `Term` TextChoices (`spring`/`summer`/`fall`/`winter`).
  `name` itself is repurposed: it remains the LMS-synced name while
  `display_name` resolves override-then-LMS. `lms_description`/
  `lms_term` store `""` and `lms_year` stores NULL when the provider
  supplies nothing; the API normalizes blanks to `null`.
- `ProviderCourse` gains `description` (Canvas `public_description`)
  and `term_name` (enrollment term via `include[]=term`); the Canvas
  adapter requests both in the existing `list_courses` call.
- `sync_connection_metadata` refreshes `name`, `lms_time_zone`,
  `lms_description`, `lms_term`, `lms_year` on verified-instructor
  syncs and never writes `*_override` fields.
- `GET/PATCH /api/v1/courses/{id}/settings/` returns effective values
  plus `lms_*` defaults; GET is member-readable, PATCH requires the
  instructor role (TAs → 403, non-members → 404), and `null` in a
  PATCH field clears that override back to the LMS default. A value
  equal to the LMS default is stored as `NULL` (no redundant override);
  an emptied description is a valid explicit blank. There is no
  explicit-empty term/year: clearing those overrides always reverts to
  the provider value, which the UI labels "LMS default".
- The frontend gains a Settings tab after Roster, an editable form for
  instructors with per-field "LMS default:" hints and a "Reset to LMS
  defaults" action, a read-only view for TAs, and a course-details
  section on the Overview page.

## Rationale

Keeping resolution server-side means the API contract, exports, and
any future consumer automatically agree on what "the course name" is.
Caching LMS defaults (rather than re-deriving them) keeps the settings
page cheap and makes "reset to LMS default" a pure override clear.
Separating override from LMS value preserves provenance: sync can
update defaults without ever clobbering instructor intent.

## Consequences and tradeoffs

- Migration 0011 adds eight columns to `courses_course` (the four
  overrides are nullable; the `lms_*` caches default to empty/NULL);
  existing rows fall back to current `name` behavior via NULL overrides
  and empty `lms_*` caches (term/year show as unset until the next
  sync). Admin/debug `__str__` representations on related models still
  show the LMS-synced `name`; `Course.__str__` uses `display_name`.
- `CourseSerializer` now exposes effective `name`/`description`/`term`/
  `year`; consumers that previously read raw synced fields must use the
  serializer or the model properties — the `course_name` source in
  `accounts/api.py` was switched to `display_name`.
- Canvas courses without an enrollment term or public description
  yield empty `lms_term`/`lms_description` (normalized to `null` at the
  API); the UI shows "not provided" and instructors can still set
  explicit values.
- Term labels Canvas uses that don't parse (e.g. "Mini-term") leave
  `term`/`year` unset rather than guessing; instructors can override.
- Verification: backend pytest (settings API authz/semantics, sync
  default refresh, Canvas adapter mapping), OpenAPI + TS type drift
  check, Vitest coverage of the settings page states.
