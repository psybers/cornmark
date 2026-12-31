/**
 * Typed API client for the CornMark REST API.
 *
 * Types are generated from contracts/openapi.json (see `pnpm api:types`);
 * regenerate them whenever the backend contract changes and run the drift
 * check (`scripts/check-api-drift.sh`). Session cookies are sent
 * automatically; unsafe requests fetch the CSRF token from
 * `/api/v1/auth/csrf/` once and send it in `X-CSRFToken` (ADR 0003/0012).
 */

import type { components, paths } from "./schema";
import { withObserverParam } from "../lib/observer";
import type { StudentNameSort } from "../lib/studentNameSort";

export type HealthResponse =
  paths["/api/v1/health/"]["get"]["responses"][200]["content"]["application/json"];

export type CsrfTokenResponse =
  paths["/api/v1/auth/csrf/"]["get"]["responses"][200]["content"]["application/json"];

export type LoginRequest =
  paths["/api/v1/auth/login/"]["post"]["requestBody"]["content"]["application/json"];

export type LoginResponse =
  paths["/api/v1/auth/login/"]["post"]["responses"][200]["content"]["application/json"];

export type CurrentUser =
  paths["/api/v1/auth/me/"]["get"]["responses"][200]["content"]["application/json"];

/** Error envelope returned by the API: {code, detail, field_errors?, request_id}. */
export type ApiErrorBody = components["schemas"]["ErrorEnvelope"];

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string;
  readonly fieldErrors?: ApiErrorBody["field_errors"];

  constructor(status: number, body: ApiErrorBody) {
    super(body.detail);
    this.name = "ApiError";
    this.status = status;
    this.code = body.code;
    this.requestId = body.request_id;
    this.fieldErrors = body.field_errors;
  }
}

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

let csrfToken: string | null = null;
let csrfTokenPromise: Promise<string> | null = null;

/** Fetch (and cache) the CSRF token; concurrent callers share one request. */
function ensureCsrfToken(): Promise<string> {
  if (csrfToken) {
    return Promise.resolve(csrfToken);
  }
  csrfTokenPromise ??= apiFetch<CsrfTokenResponse>("/api/v1/auth/csrf/")
    .then((body) => {
      csrfToken = body.csrf_token;
      return csrfToken;
    })
    .finally(() => {
      csrfTokenPromise = null;
    });
  return csrfTokenPromise;
}

export async function apiFetch<T>(path: string, init?: RequestInit, retried = false): Promise<T> {
  const method = (init?.method ?? "GET").toUpperCase();
  const unsafe = !SAFE_METHODS.has(method);
  const token = unsafe ? await ensureCsrfToken() : null;

  const requestPath = path.startsWith("/api/v1/learner/courses/")
    ? withObserverParam(path)
    : path;
  const response = await fetch(requestPath, {
    credentials: "include",
    ...init,
    headers: {
      Accept: "application/json",
      ...(init?.body && !(init.body instanceof FormData)
        ? { "Content-Type": "application/json" }
        : {}),
      ...(token ? { "X-CSRFToken": token } : {}),
      ...init?.headers,
    },
  });

  const body: unknown = await response.json().catch(() => null);

  if (!response.ok) {
    // An expired/revoked session should send the user to log in rather
    // than surface a raw auth error on whatever page they were on.
    // Auth endpoints are exempt: /auth/me/ is the session probe and
    // /auth/login/ reports bad credentials as an error to display.
    // Public infra endpoints (health/config) are exempt too — they are
    // AllowAny, so a 401 there cannot mean an expired session.
    if (
      response.status === 401 &&
      !path.startsWith("/api/v1/auth/") &&
      !path.startsWith("/api/v1/health/") &&
      !path.startsWith("/api/v1/config/") &&
      typeof window !== "undefined"
    ) {
      window.dispatchEvent(new CustomEvent("cornmark:unauthenticated"));
    }
    const errorBody = body as Partial<ApiErrorBody> | null;
    // A stale CSRF token (e.g. after session rotation) gets one retry.
    if (!retried && response.status === 403 && errorBody?.code === "csrf_failed") {
      csrfToken = null;
      return apiFetch<T>(path, init, true);
    }
    throw new ApiError(response.status, {
      code: errorBody?.code ?? "unknown_error",
      detail: errorBody?.detail ?? `Request failed with status ${response.status}.`,
      field_errors: errorBody?.field_errors,
      request_id: errorBody?.request_id ?? "",
    });
  }

  return body as T;
}

export function getHealth(): Promise<HealthResponse> {
  return apiFetch<HealthResponse>("/api/v1/health/");
}

export type AppConfig =
  paths["/api/v1/config/"]["get"]["responses"][200]["content"]["application/json"];

/** Public deployment flags (demo mode etc.) for pre-auth UI. */
export function getAppConfig(): Promise<AppConfig> {
  return apiFetch<AppConfig>("/api/v1/config/");
}

export function getCsrfToken(): Promise<CsrfTokenResponse> {
  return apiFetch<CsrfTokenResponse>("/api/v1/auth/csrf/");
}

export function getMe(): Promise<CurrentUser> {
  return apiFetch<CurrentUser>("/api/v1/auth/me/");
}

export type UpdateMeRequest = NonNullable<
  paths["/api/v1/auth/me/"]["patch"]["requestBody"]
>["content"]["application/json"];

export type ChangePasswordRequest = NonNullable<
  paths["/api/v1/auth/me/password/"]["post"]["requestBody"]
>["content"]["application/json"];

export type PasswordResetRequest = NonNullable<
  paths["/api/v1/auth/password-reset/"]["post"]["requestBody"]
>["content"]["application/json"];

export type PasswordResetResponse =
  paths["/api/v1/auth/password-reset/"]["post"]["responses"][200]["content"]["application/json"];

export type PasswordResetConfirmRequest = NonNullable<
  paths["/api/v1/auth/password-reset/confirm/"]["post"]["requestBody"]
>["content"]["application/json"];

/** Update the signed-in user's display name (first/last name). */
export function updateMe(data: UpdateMeRequest): Promise<CurrentUser> {
  return apiFetch<CurrentUser>("/api/v1/auth/me/", {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export function changePassword(data: ChangePasswordRequest): Promise<void> {
  return apiFetch<void>("/api/v1/auth/me/password/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

/** Request a password-reset email; the response is intentionally uniform. */
export function requestPasswordReset(data: PasswordResetRequest): Promise<PasswordResetResponse> {
  return apiFetch<PasswordResetResponse>("/api/v1/auth/password-reset/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function confirmPasswordReset(data: PasswordResetConfirmRequest): Promise<void> {
  return apiFetch<void>("/api/v1/auth/password-reset/confirm/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export type NotificationPreferences =
  paths["/api/v1/notifications/preferences/"]["get"]["responses"][200]["content"]["application/json"];

export type UpdateNotificationPreferencesRequest = NonNullable<
  paths["/api/v1/notifications/preferences/"]["patch"]["requestBody"]
>["content"]["application/json"];

export function getNotificationPreferences(): Promise<NotificationPreferences> {
  return apiFetch<NotificationPreferences>("/api/v1/notifications/preferences/");
}

export function updateNotificationPreferences(
  data: UpdateNotificationPreferencesRequest,
): Promise<NotificationPreferences> {
  return apiFetch<NotificationPreferences>("/api/v1/notifications/preferences/", {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export async function login(email: string, password: string): Promise<LoginResponse> {
  const payload: LoginRequest = { email, password };
  const user = await apiFetch<LoginResponse>("/api/v1/auth/login/", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  // Django rotates the CSRF token when the session key cycles on login, so
  // the cached token is stale immediately afterwards.
  csrfToken = null;
  return user;
}

export function logout(): Promise<void> {
  return apiFetch<void>("/api/v1/auth/logout/", { method: "POST" });
}

// --- Courses / LMS sync (P02-03) -------------------------------------------

export type Course =
  paths["/api/v1/courses/"]["get"]["responses"][200]["content"]["application/json"]["results"][number];

export type CourseListResponse =
  paths["/api/v1/courses/"]["get"]["responses"][200]["content"]["application/json"];

export type Assignment = components["schemas"]["Assignment"];

export type AssignmentListResponse =
  paths["/api/v1/courses/{course_id}/assignments/"]["get"]["responses"][200]["content"]["application/json"];

export type Job = components["schemas"]["Job"];
export type JobDetail = components["schemas"]["JobDetail"];
export type JobItemDetail = JobDetail["items"][number];

export type CourseJobListResponse =
  paths["/api/v1/courses/{course_id}/jobs/"]["get"]["responses"][200]["content"]["application/json"];

export type Connection = components["schemas"]["LmsConnection"];
export type ConnectionListResponse =
  paths["/api/v1/lms/connections/"]["get"]["responses"][200]["content"]["application/json"];

export function listCourses(): Promise<CourseListResponse> {
  return apiFetch<CourseListResponse>("/api/v1/courses/");
}

export type CourseCreatePayload = {
  name: string;
  description?: string | null;
  term?: string | null;
  year?: number | null;
};

/** Create a CornMark-native course with no LMS/LTI connection (ADR 0109). */
export function createCourse(data: CourseCreatePayload): Promise<Course> {
  return apiFetch<Course>("/api/v1/courses/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

/** Fetch every course page; the API paginates at 50 rows. */
export async function listAllCourses(): Promise<CourseListResponse["results"]> {
  const all: CourseListResponse["results"] = [];
  let url: string | null = "/api/v1/courses/";
  while (url) {
    const page: CourseListResponse = await apiFetch<CourseListResponse>(url);
    all.push(...page.results);
    const next = page.next;
    url = next
      ? `${new URL(next, window.location.origin).pathname}${new URL(next, window.location.origin).search}`
      : null;
  }
  return all;
}

export type CourseDetail =
  paths["/api/v1/courses/{course_id}/"]["get"]["responses"][200]["content"]["application/json"];

export function getCourse(courseId: string): Promise<CourseDetail> {
  return apiFetch<CourseDetail>(`/api/v1/courses/${courseId}/`);
}

// --- Course settings --------------------------------------------------------

export type CourseSettings = components["schemas"]["CourseSettings"];
export type CourseSettingsUpdate = components["schemas"]["PatchedCourseSettingsUpdate"];

export function getCourseSettings(courseId: string): Promise<CourseSettings> {
  return apiFetch<CourseSettings>(`/api/v1/courses/${courseId}/settings/`);
}

/** Update instructor course-settings overrides; `null` clears a field back
 * to its LMS-synced default. */
export function updateCourseSettings(
  courseId: string,
  data: CourseSettingsUpdate,
): Promise<CourseSettings> {
  return apiFetch<CourseSettings>(`/api/v1/courses/${courseId}/settings/`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export function listAssignments(courseId: string): Promise<AssignmentListResponse> {
  return apiFetch<AssignmentListResponse>(`/api/v1/courses/${courseId}/assignments/`);
}

/** Retrieve one course-scoped assignment and its workflow-mapping signals. */
export function getAssignment(courseId: string, assignmentId: number): Promise<Assignment> {
  return apiFetch<Assignment>(`/api/v1/courses/${courseId}/assignments/${assignmentId}/`);
}

/** Fetch every assignment page for a course; the API paginates at 50 rows. */
export async function listAllAssignments(
  courseId: string,
): Promise<AssignmentListResponse["results"]> {
  const all: AssignmentListResponse["results"] = [];
  let url: string | null = `/api/v1/courses/${courseId}/assignments/`;
  while (url) {
    const page: AssignmentListResponse = await apiFetch<AssignmentListResponse>(url);
    all.push(...page.results);
    const next = page.next;
    url = next
      ? `${new URL(next, window.location.origin).pathname}${new URL(next, window.location.origin).search}`
      : null;
  }
  return all;
}

export type ExamAttention = components["schemas"]["ExamAttention"];

/** Compact non-identifying attention counts for the course's exams. */
export function listExamAttention(courseId: string): Promise<ExamAttention[]> {
  return apiFetch<ExamAttention[]>(`/api/v1/courses/${courseId}/exam-attention/`);
}

export type AssignmentRegradeWindow = components["schemas"]["AssignmentRegradeWindow"];
export type AssignmentRegradeWindowUpdate =
  components["schemas"]["PatchedAssignmentRegradeWindowUpdate"];

function assignmentRegradeWindowBase(courseId: string, assignmentId: number): string {
  return `/api/v1/courses/${courseId}/assignments/${assignmentId}/regrade-window/`;
}

export function getAssignmentRegradeWindow(
  courseId: string,
  assignmentId: number,
): Promise<AssignmentRegradeWindow> {
  return apiFetch<AssignmentRegradeWindow>(
    assignmentRegradeWindowBase(courseId, assignmentId),
  );
}

export function updateAssignmentRegradeWindow(
  courseId: string,
  assignmentId: number,
  body: AssignmentRegradeWindowUpdate,
): Promise<AssignmentRegradeWindow> {
  return apiFetch<AssignmentRegradeWindow>(
    assignmentRegradeWindowBase(courseId, assignmentId),
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

export type AssignmentGradingSetupPolicy =
  components["schemas"]["AssignmentGradingSetupPolicy"];
export type AssignmentGradingSetupPolicyUpdate =
  components["schemas"]["PatchedAssignmentGradingSetupPolicyUpdate"];

function assignmentGradingSetupPolicyBase(courseId: string, assignmentId: number): string {
  return `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading-setup-edit-policy/`;
}

export function getAssignmentGradingSetupPolicy(
  courseId: string,
  assignmentId: number,
): Promise<AssignmentGradingSetupPolicy> {
  return apiFetch<AssignmentGradingSetupPolicy>(
    assignmentGradingSetupPolicyBase(courseId, assignmentId),
  );
}

export function updateAssignmentGradingSetupPolicy(
  courseId: string,
  assignmentId: number,
  body: AssignmentGradingSetupPolicyUpdate,
): Promise<AssignmentGradingSetupPolicy> {
  return apiFetch<AssignmentGradingSetupPolicy>(
    assignmentGradingSetupPolicyBase(courseId, assignmentId),
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

/** Create a CornMark-native coursework with no LMS counterpart yet
 * (LTI-linked courses and disconnected courses; ADRs 0101/0109). */
export function createLocalAssignment(
  courseId: string,
  data: { name: string; points_possible: string },
): Promise<Assignment> {
  return apiFetch<Assignment>(`/api/v1/courses/${courseId}/assignments/local/`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export type PackageArtifact = components["schemas"]["Artifact"];
export type ExportableAssessment = {
  kind: "exam" | "pdf_assignment" | "quiz" | "code_project";
  id: number;
  assignment_id: number;
  name: string;
  points_possible: string;
};
export type PackageAssessmentSummary = {
  key: string;
  kind: ExportableAssessment["kind"];
  kind_label: string;
  name: string;
  points_possible: string;
  asset_count: number;
  counts: Record<string, number>;
};
export type PackageSummary = {
  includes_settings: boolean;
  has_teaching_defaults: boolean;
  assessments: PackageAssessmentSummary[];
  plan?: Record<string, {
    create_new: boolean;
    target_assignment_id: number | null;
    name: string;
    points_possible: string;
  }>;
  apply_teaching_defaults?: boolean;
};

function packageBase(courseId: string): string {
  return `/api/v1/courses/${courseId}/assessment-packages`;
}

export function packageSummary(artifact: PackageArtifact): PackageSummary | null {
  const summary = artifact.summary as Partial<PackageSummary> | null;
  return summary && Array.isArray(summary.assessments) ? summary as PackageSummary : null;
}

export function listExportableAssessments(courseId: string): Promise<ExportableAssessment[]> {
  return apiFetch<ExportableAssessment[]>(`${packageBase(courseId)}/exportable/`);
}

export function createAssessmentPackageExport(
  courseId: string,
  body: { assessments: { kind: ExportableAssessment["kind"]; id: number }[]; include_settings: boolean },
): Promise<{ artifact: PackageArtifact; job: Job }> {
  return apiFetch<{ artifact: PackageArtifact; job: Job }>(`${packageBase(courseId)}/exports/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function getAssessmentPackageExport(courseId: string, artifactId: number): Promise<PackageArtifact> {
  return apiFetch<PackageArtifact>(`${packageBase(courseId)}/exports/${artifactId}/`);
}

export function assessmentPackageExportDownloadUrl(courseId: string, artifactId: number): string {
  return `${packageBase(courseId)}/exports/${artifactId}/download/`;
}

export async function stageAssessmentPackageImport(courseId: string, file: File): Promise<PackageArtifact> {
  const form = new FormData();
  form.append("file", file);
  return apiFetch<PackageArtifact>(`${packageBase(courseId)}/imports/`, {
    method: "POST",
    body: form,
  });
}

export function getAssessmentPackageImport(courseId: string, artifactId: number): Promise<PackageArtifact> {
  return apiFetch<PackageArtifact>(`${packageBase(courseId)}/imports/${artifactId}/`);
}

export function startAssessmentPackageImport(
  courseId: string,
  artifactId: number,
  body: {
    selections: { assessment_key: string; target_assignment_id?: number | null; create_new?: boolean }[];
    apply_teaching_defaults: boolean;
  },
): Promise<PackageArtifact> {
  return apiFetch<PackageArtifact>(`${packageBase(courseId)}/imports/${artifactId}/start/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** Start (or return the active) assignment-metadata sync for a course. */
export function syncCourseMetadata(courseId: string): Promise<Job> {
  return apiFetch<Job>(`/api/v1/courses/${courseId}/jobs/`, {
    method: "POST",
    body: JSON.stringify({ kind: "lms.course_metadata" }),
  });
}

export function listCourseJobs(courseId: string): Promise<CourseJobListResponse> {
  return apiFetch<CourseJobListResponse>(`/api/v1/courses/${courseId}/jobs/`);
}

/** Fetch every course-job page; the API paginates at 50 rows. */
export async function listAllCourseJobs(courseId: string): Promise<Job[]> {
  const all: Job[] = [];
  let url: string | null = `/api/v1/courses/${courseId}/jobs/`;
  while (url) {
    const page: CourseJobListResponse = await apiFetch<CourseJobListResponse>(url);
    all.push(...page.results);
    const next = page.next;
    url = next
      ? `${new URL(next, window.location.origin).pathname}${new URL(next, window.location.origin).search}`
      : null;
  }
  return all;
}

// --- Course roster (P02-04) -------------------------------------------------

export type RosterEnrollment = components["schemas"]["RosterEnrollment"];
export type RosterReviewChange = components["schemas"]["RosterReviewChange"];

export type RosterListResponse =
  paths["/api/v1/courses/{course_id}/roster/"]["get"]["responses"][200]["content"]["application/json"];

export function listRoster(courseId: string): Promise<RosterListResponse> {
  return apiFetch<RosterListResponse>(`/api/v1/courses/${courseId}/roster/`);
}

/** Search the cached roster by name/ID (P03-04 Verify Matches). */
export function searchRoster(
  courseId: string,
  q: string,
): Promise<RosterListResponse> {
  return apiFetch<RosterListResponse>(
    `/api/v1/courses/${courseId}/roster/?q=${encodeURIComponent(q)}`,
  );
}

/** Fetch every roster page; the API paginates at 50 rows. */
export async function listAllRoster(courseId: string): Promise<RosterEnrollment[]> {
  const all: RosterEnrollment[] = [];
  let url: string | null = `/api/v1/courses/${courseId}/roster/`;
  while (url) {
    const page: RosterListResponse = await apiFetch<RosterListResponse>(url);
    all.push(...page.results);
    const next = page.next;
    url = next ? `${new URL(next, window.location.origin).pathname}${new URL(next, window.location.origin).search}` : null;
  }
  return all;
}

export type StaffEnrollment = components["schemas"]["StaffEnrollment"];

export type StaffRosterListResponse =
  paths["/api/v1/courses/{course_id}/roster/staff/"]["get"]["responses"][200]["content"]["application/json"];

/** Fetch every provider-staff roster page (instructors/TAs). */
export async function listAllRosterStaff(courseId: string): Promise<StaffEnrollment[]> {
  const all: StaffEnrollment[] = [];
  let url: string | null = `/api/v1/courses/${courseId}/roster/staff/`;
  while (url) {
    const page: StaffRosterListResponse = await apiFetch<StaffRosterListResponse>(url);
    all.push(...page.results);
    const next = page.next;
    url = next
      ? `${new URL(next, window.location.origin).pathname}${new URL(next, window.location.origin).search}`
      : null;
  }
  return all;
}

export type RosterReviewRequest = components["schemas"]["RosterReviewRequest"];

export type RosterReviewResult =
  paths["/api/v1/courses/{course_id}/roster/review/"]["post"]["responses"][200]["content"]["application/json"];

/** Instructor: clear roster "Changed — review" flags (specific rows or all flagged). */
export function reviewRosterChanges(
  courseId: string,
  body: RosterReviewRequest,
): Promise<RosterReviewResult> {
  return apiFetch<RosterReviewResult>(`/api/v1/courses/${courseId}/roster/review/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export type UpdateRosterEnrollment = components["schemas"]["PatchedUpdateRosterEnrollment"];
export type RosterEnrollmentDeleteResponse = components["schemas"]["RosterEnrollmentDeleteResponse"];

/** Instructor: edit a manually added student roster row. */
export function updateRosterEnrollment(
  courseId: string,
  enrollmentId: string,
  body: UpdateRosterEnrollment,
): Promise<RosterEnrollment> {
  return apiFetch<RosterEnrollment>(
    `/api/v1/courses/${courseId}/roster/enrollments/${enrollmentId}/`,
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

/** Instructor: delete an unused student row or deactivate a history-bearing one. */
export function deleteRosterEnrollment(
  courseId: string,
  enrollmentId: string,
): Promise<RosterEnrollmentDeleteResponse> {
  return apiFetch<RosterEnrollmentDeleteResponse>(
    `/api/v1/courses/${courseId}/roster/enrollments/${enrollmentId}/`,
    { method: "DELETE" },
  );
}

export type UpdateStaffEnrollment = components["schemas"]["PatchedUpdateStaffEnrollment"];

/** Instructor: override the displayed role of an unlinked provider staff row. */
export function updateRosterStaffEnrollment(
  courseId: string,
  staffEnrollmentId: string,
  body: UpdateStaffEnrollment,
): Promise<StaffEnrollment> {
  return apiFetch<StaffEnrollment>(
    `/api/v1/courses/${courseId}/roster/staff/${staffEnrollmentId}/`,
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

/** Instructor: delete a provider staff cache row locally; sync may re-import it. */
export function deleteRosterStaffEnrollment(
  courseId: string,
  staffEnrollmentId: string,
): Promise<void> {
  return apiFetch<void>(`/api/v1/courses/${courseId}/roster/staff/${staffEnrollmentId}/`, {
    method: "DELETE",
  });
}

export type ManualRosterAdd = components["schemas"]["ManualRosterAdd"];
export type ManualRosterAddResponse = components["schemas"]["ManualRosterAddResponse"];

/** Instructor: manually add a student roster row or course staff member. */
export function addManualRosterEntry(
  courseId: string,
  body: ManualRosterAdd,
): Promise<ManualRosterAddResponse> {
  return apiFetch<ManualRosterAddResponse>(`/api/v1/courses/${courseId}/roster/manual/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** Start (or return the active) roster sync for a course. */
export function syncCourseRoster(courseId: string): Promise<Job> {
  return apiFetch<Job>(`/api/v1/courses/${courseId}/jobs/`, {
    method: "POST",
    body: JSON.stringify({ kind: "lms.roster_sync" }),
  });
}

// --- Course staff membership ------------------------------------------------

export type CourseMember = components["schemas"]["CourseMember"];

export type CourseMemberListResponse =
  paths["/api/v1/courses/{course_id}/members/"]["get"]["responses"][200]["content"]["application/json"];

/** Fetch every member page; the API paginates. */
export async function listAllCourseMembers(courseId: string): Promise<CourseMember[]> {
  const all: CourseMember[] = [];
  let url: string | null = `/api/v1/courses/${courseId}/members/`;
  while (url) {
    const page: CourseMemberListResponse = await apiFetch<CourseMemberListResponse>(url);
    all.push(...page.results);
    const next = page.next;
    url = next
      ? `${new URL(next, window.location.origin).pathname}${new URL(next, window.location.origin).search}`
      : null;
  }
  return all;
}

export type UpdateCourseMember = components["schemas"]["PatchedUpdateMember"];

/** Instructor: edit course-scoped staff membership role/SIS metadata. */
export function updateCourseMember(
  courseId: string,
  memberId: string,
  body: UpdateCourseMember,
): Promise<CourseMember> {
  return apiFetch<CourseMember>(`/api/v1/courses/${courseId}/members/${memberId}/`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

/** Instructor: remove a staff member's course access. */
export function deleteCourseMember(courseId: string, memberId: string): Promise<void> {
  return apiFetch<void>(`/api/v1/courses/${courseId}/members/${memberId}/`, {
    method: "DELETE",
  });
}

export function listConnections(): Promise<ConnectionListResponse> {
  return apiFetch<ConnectionListResponse>("/api/v1/lms/connections/");
}

/** Start (or return the active) connection metadata sync. */
export function syncConnectionMetadata(connectionId: string): Promise<Job> {
  return apiFetch<Job>(`/api/v1/lms/connections/${connectionId}/sync/`, {
    method: "POST",
  });
}

export function listConnectionJobs(connectionId: string): Promise<CourseJobListResponse> {
  return apiFetch<CourseJobListResponse>(`/api/v1/lms/connections/${connectionId}/jobs/`);
}

export function getConnectionJob(
  connectionId: string,
  jobId: string,
): Promise<JobDetail> {
  return apiFetch<JobDetail>(`/api/v1/lms/connections/${connectionId}/jobs/${jobId}/`);
}

// Provider keys come from the backend registry and grow over time, so
// the client treats them as open strings rather than the generated enum.
export type ConnectionCreate = Omit<
  components["schemas"]["ConnectionCreate"],
  "provider"
> & { provider: string };
export type ConnectionUpdate = components["schemas"]["PatchedConnectionUpdate"];

export function createConnection(data: ConnectionCreate): Promise<Connection> {
  return apiFetch<Connection>("/api/v1/lms/connections/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

/** Reconnect: replace the stored token and/or base URL. */
export function updateConnection(
  connectionId: string,
  data: ConnectionUpdate,
): Promise<Connection> {
  return apiFetch<Connection>(`/api/v1/lms/connections/${connectionId}/`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

/** Fetch the provider's OAuth authorize URL for an oauth2 connection. */
export function authorizeConnection(
  connectionId: string,
): Promise<{ authorization_url: string }> {
  return apiFetch<{ authorization_url: string }>(
    `/api/v1/lms/connections/${connectionId}/authorize/`,
  );
}

export function deleteConnection(connectionId: string): Promise<void> {
  return apiFetch<void>(`/api/v1/lms/connections/${connectionId}/`, {
    method: "DELETE",
  });
}

// --- Exam templates (P03-02) -------------------------------------------

export type ExamTemplate =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/exam-template/"]["get"]["responses"][200]["content"]["application/json"];

export type ExamTemplateRevision = ExamTemplate["current_revision"];

export type ExamRegion = {
  kind: "name" | "id" | "question" | "marker";
  page: number;
  rect: [number, number, number, number];
  /** Leaf question id; present only on kind "question" regions. */
  question_id?: number;
};

export type ExamTemplateSettings = { rotation_degrees?: number };

export type CropPreviewResponse = {
  crops: { kind: string; image: string; image_enhanced?: string }[];
};

/** Student-ink enhancement variant: "" serves original bytes, "enhance"
 * returns the dark-red-tinted render of detected handwriting. */
export type InkVariant = "" | "enhance";

export type ExamDuplicateResult = components["schemas"]["ExamDuplicateResult"];
export type ExamDuplicateBody = components["schemas"]["ExamDuplicateRequest"];

export function duplicateExam(
  courseId: string,
  assignmentId: number,
  body: ExamDuplicateBody,
): Promise<ExamDuplicateResult> {
  return apiFetch<ExamDuplicateResult>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/exam-duplicate/`,
    {
      method: "POST",
      body: JSON.stringify(body),
    },
  );
}

function examBase(courseId: string, assignmentId: number): string {
  return `/api/v1/courses/${courseId}/assignments/${assignmentId}/exam-template`;
}

export function getExamTemplate(
  courseId: string,
  assignmentId: number,
): Promise<ExamTemplate> {
  return apiFetch<ExamTemplate>(`${examBase(courseId, assignmentId)}/`);
}

export function uploadExamTemplate(
  courseId: string,
  assignmentId: number,
  file: File,
): Promise<ExamTemplate> {
  const form = new FormData();
  form.append("file", file);
  return apiFetch<ExamTemplate>(`${examBase(courseId, assignmentId)}/`, {
    method: "POST",
    body: form,
  });
}

export function deleteExamTemplate(
  courseId: string,
  assignmentId: number,
): Promise<void> {
  return apiFetch<void>(`${examBase(courseId, assignmentId)}/`, {
    method: "DELETE",
  });
}

export function updateExamTemplateRevision(
  courseId: string,
  assignmentId: number,
  revisionId: number,
  body: { regions?: ExamRegion[]; settings?: ExamTemplateSettings },
): Promise<ExamTemplateRevision> {
  return apiFetch<ExamTemplateRevision>(
    `${examBase(courseId, assignmentId)}/revisions/${revisionId}/`,
    { method: "PUT", body: JSON.stringify(body) },
  );
}

/** Same-origin URL for the rendered template page (session cookie auth). */
export function examTemplatePageImageUrl(
  courseId: string,
  assignmentId: number,
  revisionId: number,
  page: number,
): string {
  return `${examBase(courseId, assignmentId)}/revisions/${revisionId}/pages/${page}/render/`;
}

export function previewExamTemplateCrops(
  courseId: string,
  assignmentId: number,
  revisionId: number,
  file: File,
  page: number,
  ink?: "enhance" | "both",
): Promise<CropPreviewResponse> {
  const form = new FormData();
  form.append("file", file);
  form.append("page", String(page));
  if (ink) form.append("ink", ink);
  return apiFetch<CropPreviewResponse>(
    `${examBase(courseId, assignmentId)}/revisions/${revisionId}/preview-crops/`,
    { method: "POST", body: form },
  );
}

/** PUT a new template revision, optionally replacing the blank PDF. */
export function updateExamTemplateRevisionForm(
  courseId: string,
  assignmentId: number,
  revisionId: number,
  body: { regions?: ExamRegion[]; settings?: ExamTemplateSettings },
  file?: File | null,
): Promise<ExamTemplateRevision> {
  const form = new FormData();
  if (body.regions) form.append("regions", JSON.stringify(body.regions));
  if (body.settings) form.append("settings", JSON.stringify(body.settings));
  if (file) form.append("file", file);
  return apiFetch<ExamTemplateRevision>(
    `${examBase(courseId, assignmentId)}/revisions/${revisionId}/`,
    { method: "PUT", body: form },
  );
}

// --- Exam template versions (ADR 0058) -----------------------------------

export type TemplateVersion =
  components["schemas"]["TemplateVersion"];

export type TemplateVersionCreateResult = {
  version: TemplateVersion;
  warnings?: string[];
};

export function listTemplateVersions(
  courseId: string,
  assignmentId: number,
): Promise<TemplateVersion[]> {
  return apiFetch<TemplateVersion[]>(`${examBase(courseId, assignmentId)}/versions/`);
}

/** Reorder-only version creation (JSON): regions auto-remap through the
 * page permutation, so no PDF upload or re-marking is needed. */
export function createReorderedTemplateVersion(
  courseId: string,
  assignmentId: number,
  input: {
    sourceVersionId: number;
    pageOrder: number[];
    label?: string;
    markerTexts?: string[];
  },
): Promise<TemplateVersionCreateResult> {
  return apiFetch<TemplateVersionCreateResult>(
    `${examBase(courseId, assignmentId)}/versions/`,
    {
      method: "POST",
      body: JSON.stringify({
        mode: "reorder",
        source_version_id: input.sourceVersionId,
        page_order: input.pageOrder,
        label: input.label || undefined,
        marker_texts: input.markerTexts ?? [],
      }),
    },
  );
}

/** Upload-based version creation. ``mode`` is ``blank`` (mark from
 * scratch), ``index`` (copy regions by page index), or ``permutation``
 * (copy regions remapped through ``pageOrder``). */
export function createUploadedTemplateVersion(
  courseId: string,
  assignmentId: number,
  file: File,
  input: {
    mode: "blank" | "index" | "permutation";
    sourceVersionId?: number;
    pageOrder?: number[];
    label?: string;
    markerTexts?: string[];
    applicableQuestionIds?: number[];
  },
): Promise<TemplateVersionCreateResult> {
  const form = new FormData();
  form.append("file", file);
  form.append("mode", input.mode);
  if (input.sourceVersionId !== undefined) {
    form.append("source_version_id", String(input.sourceVersionId));
  }
  if (input.pageOrder) form.append("page_order", JSON.stringify(input.pageOrder));
  if (input.label) form.append("label", input.label);
  form.append("marker_texts", JSON.stringify(input.markerTexts ?? []));
  if (input.applicableQuestionIds) {
    form.append(
      "applicable_questions",
      JSON.stringify(input.applicableQuestionIds),
    );
  }
  return apiFetch<TemplateVersionCreateResult>(
    `${examBase(courseId, assignmentId)}/versions/`,
    { method: "POST", body: form },
  );
}

export function updateTemplateVersion(
  courseId: string,
  assignmentId: number,
  versionId: number,
  body: {
    label?: string;
    markerTexts?: string[];
    expectedRevision?: number;
  },
): Promise<TemplateVersion> {
  return apiFetch<TemplateVersion>(
    `${examBase(courseId, assignmentId)}/versions/${versionId}/`,
    {
      method: "PATCH",
      body: JSON.stringify({
        label: body.label,
        marker_texts: body.markerTexts,
        expected_revision: body.expectedRevision,
      }),
    },
  );
}

/** CAS update of the version's applicable leaf-question set. */
export function updateVersionQuestions(
  courseId: string,
  assignmentId: number,
  versionId: number,
  questionIds: number[],
  expectedRevision: number,
): Promise<TemplateVersion> {
  return apiFetch<TemplateVersion>(
    `${examBase(courseId, assignmentId)}/versions/${versionId}/questions/`,
    {
      method: "PUT",
      body: JSON.stringify({
        question_ids: questionIds,
        expected_revision: expectedRevision,
      }),
    },
  );
}

// --- Scan batches and packets (P03-03) ----------------------------------

export type ScanBatchVersionDetection = {
  status?: string;
  version_id?: number | null;
  label?: string | null;
  read?: string;
  detail?: string;
};

export type ScanBatch = {
  id: number;
  packet_count: number;
  job_id: number | null;
  version: number | null;
  version_label: string | null;
  version_hold: boolean;
  page_correction_hold: boolean;
  version_detection: ScanBatchVersionDetection;
  original_filename: string;
  page_count: number;
  ignored_page_count: number;
  status: string;
  error: string;
  created_at: string;
};

export type ExamPacket = {
  id: number;
  packet_index: number;
  page_map: number[];
  page_map_history: unknown[];
  page_order_version: number;
  status: string;
  student_name: string | null;
  created_at: string;
  updated_at: string;
};

export type ScanBatchDetail = ScanBatch & {
  packets: ExamPacket[];
  packet_size: number | null;
  page_order: number[];
  ignored_pages: number[];
  page_order_history: unknown[];
  page_order_version: number;
};

function batchBase(courseId: string, assignmentId: number): string {
  return `/api/v1/courses/${courseId}/assignments/${assignmentId}/exam-batches`;
}

export type ScanBatchList = Omit<components["schemas"]["ScanBatchList"], "results"> & {
  results: ScanBatch[];
};

export function listScanBatches(
  courseId: string,
  assignmentId: number,
): Promise<ScanBatchList> {
  return apiFetch<ScanBatchList>(`${batchBase(courseId, assignmentId)}/`);
}

export function uploadScanBatch(
  courseId: string,
  assignmentId: number,
  file: File,
  versionId?: number,
): Promise<ScanBatch> {
  const form = new FormData();
  form.append("file", file);
  if (versionId !== undefined) form.append("version_id", String(versionId));
  return apiFetch<ScanBatch>(`${batchBase(courseId, assignmentId)}/`, {
    method: "POST",
    body: form,
  });
}

/** Reassign a batch's version while it has no packets yet. */
export function setScanBatchVersion(
  courseId: string,
  assignmentId: number,
  batchId: number,
  versionId: number,
): Promise<ScanBatch> {
  return apiFetch<ScanBatch>(
    `${batchBase(courseId, assignmentId)}/${batchId}/version/`,
    { method: "PUT", body: JSON.stringify({ version_id: versionId }) },
  );
}

export function getScanBatch(
  courseId: string,
  assignmentId: number,
  batchId: number,
): Promise<ScanBatchDetail> {
  return apiFetch<ScanBatchDetail>(`${batchBase(courseId, assignmentId)}/${batchId}/`);
}

export function deleteScanBatch(
  courseId: string,
  assignmentId: number,
  batchId: number,
): Promise<null> {
  return apiFetch<null>(`${batchBase(courseId, assignmentId)}/${batchId}/`, {
    method: "DELETE",
  });
}

export function reorderPacketPages(
  courseId: string,
  assignmentId: number,
  packetId: number,
  pageMap: number[],
): Promise<ExamPacket> {
  return apiFetch<ExamPacket>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/exam-packets/${packetId}/page-order/`,
    { method: "PUT", body: JSON.stringify({ page_map: pageMap }) },
  );
}

/** Save a staged whole-batch layout: full source order plus explicit ignored pages. */
export function saveScanBatchPageLayout(
  courseId: string,
  assignmentId: number,
  batchId: number,
  input: {
    pageOrder: number[];
    ignoredPages: number[];
    expectedPageOrderVersion: number;
  },
): Promise<ScanBatchDetail> {
  return apiFetch<ScanBatchDetail>(
    `${batchBase(courseId, assignmentId)}/${batchId}/page-order/`,
    {
      method: "PUT",
      body: JSON.stringify({
        page_order: input.pageOrder,
        ignored_pages: input.ignoredPages,
        expected_page_order_version: input.expectedPageOrderVersion,
      }),
    },
  );
}

/** Same-origin URL for a rendered batch scan page (session cookie auth). */
export function batchPageImageUrl(
  courseId: string,
  assignmentId: number,
  batchId: number,
  page: number,
  ink: InkVariant = "",
  pageOrderVersion?: number,
): string {
  const base = `${batchBase(courseId, assignmentId)}/${batchId}/pages/${page}/render/`;
  const raw = ink ? `${base}?ink=${ink}` : base;
  // Enhanced renders align through the batch layout, while the render
  // endpoint is immutable-cacheable. Include the layout version when a
  // caller displays correction state so a saved reorder/re-split cannot
  // reuse a stale browser-cached alignment.
  const versioned =
    pageOrderVersion === undefined
      ? raw
      : `${raw}${raw.includes("?") ? "&" : "?"}v=${pageOrderVersion}`;
  return withObserverParam(versioned);
}

/** Same-origin URL for a rendered packet page (session cookie auth).
 *
 * Pass the packet's ``page_order_version`` so a page-order correction
 * busts the browser cache: the render URL is otherwise stable while
 * its content changes.
 */
export function packetPageImageUrl(
  courseId: string,
  assignmentId: number,
  packetId: number,
  page: number,
  pageOrderVersion?: number,
  ink: InkVariant = "",
): string {
  const base = `/api/v1/courses/${courseId}/assignments/${assignmentId}/exam-packets/${packetId}/pages/${page}/render/`;
  const params = new URLSearchParams();
  if (pageOrderVersion !== undefined) params.set("v", String(pageOrderVersion));
  if (ink) params.set("ink", ink);
  const query = params.toString();
  return query ? `${base}?${query}` : base;
}

// --- Verify Matches (P03-04) ---------------------------------------------

export type ExamSuggestion = {
  status?: "suggested" | "ambiguous" | "unresolved" | string;
  basis?: "id" | "name" | "approximate" | null;
  enrollment_id?: number | null;
  reasons?: string[];
  template_revision?: number | null;
  engine?: string;
  engine_version?: string;
  reads?: number;
  low_confidence_reads?: number;
  stale_reads?: number;
  computed_at?: string;
};

export type ExamPacketMatch = {
  id: number;
  batch_id: number;
  version_label: string | null;
  packet_index: number;
  page_map: number[];
  page_order_version: number;
  status: "candidate" | "confirmed" | string;
  enrollment_id: number | null;
  student_name: string | null;
  suggested_enrollment_id: number | null;
  suggested_student_name: string | null;
  suggested_login_id: string | null;
  suggested_sis_user_id: string | null;
  suggested_provider_user_id: string | null;
  suggested_section: string | null;
  suggested_manually_added: boolean | null;
  suggested_enrollment_state: string | null;
  suggestion: ExamSuggestion;
  suggestion_stale: boolean;
  match_history: MatchHistoryEntry[];
  confirmed_at: string | null;
  match_version: number;
  created_at: string;
};

export type IdentityRead = {
  id: number;
  ordinal: number;
  kind: string;
  page: number;
  region: Record<string, unknown>;
  raw_text: string;
  normalized_text: string;
  confidence: number | null;
  engine: string;
  engine_version: string;
  error: string;
  created_at: string;
};

export type PacketMatchSuggestion = {
  suggestion: ExamSuggestion;
  suggested_enrollment_id: number | null;
  reads: IdentityRead[];
};

export type ExamPacketPage = {
  count: number;
  next: string | null;
  previous: string | null;
  results: ExamPacketMatch[];
};

export type IdentityCrop = {
  kind: string;
  page: number;
  rect: [number, number, number, number] | null;
  image: string;
};

export type BulkMatchItem = {
  packet_id: number;
  action: "confirm" | "unconfirm";
  enrollment_id?: number;
  expected_match_version?: number;
};

export type BulkMatchResponse = {
  results: { packet_id: number; ok: boolean; error?: string; conflict?: boolean }[];
  applied: number;
  failed: number;
};

export type MatchHistoryEntry = {
  action: string;
  by: number | null;
  at: string;
  enrollment_id?: number | null;
  previous?: { status?: string; enrollment_id?: number | null };
  reason?: string;
  [key: string]: unknown;
};

export type ExamVerification = {
  total: number;
  candidate: number;
  confirmed: number;
  all_candidates_resolved: boolean;
  complete: boolean;
};

export type IdentityCorrectionPreview =
  components["schemas"]["IdentityCorrectionPreview"];
export type IdentityCorrectionResult =
  components["schemas"]["IdentityCorrectionResult"];

export function getExamVerification(
  courseId: string,
  assignmentId: number,
): Promise<ExamVerification> {
  return apiFetch<ExamVerification>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/exam-verification/`,
  );
}

function packetsBase(courseId: string, assignmentId: number): string {
  return `/api/v1/courses/${courseId}/assignments/${assignmentId}/exam-packets`;
}

export function listExamPackets(
  courseId: string,
  assignmentId: number,
  params: {
    status?: string;
    batch?: number;
    packetNumber?: number;
    q?: string;
    suggestion?: string;
    page?: number;
  } = {},
): Promise<ExamPacketPage> {
  const qs = new URLSearchParams();
  if (params.status) qs.set("status", params.status);
  if (params.batch) qs.set("batch", String(params.batch));
  if (params.packetNumber) qs.set("packet_number", String(params.packetNumber));
  if (params.q) qs.set("q", params.q);
  if (params.suggestion) qs.set("suggestion", params.suggestion);
  if (params.page) qs.set("page", String(params.page));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<ExamPacketPage>(`${packetsBase(courseId, assignmentId)}/${suffix}`);
}

export function confirmExamPacket(
  courseId: string,
  assignmentId: number,
  packetId: number,
  enrollmentId: number,
  expectedMatchVersion?: number,
): Promise<ExamPacketMatch> {
  return apiFetch<ExamPacketMatch>(
    `${packetsBase(courseId, assignmentId)}/${packetId}/confirm/`,
    {
      method: "POST",
      body: JSON.stringify({
        enrollment_id: enrollmentId,
        expected_match_version: expectedMatchVersion,
      }),
    },
  );
}

export function unconfirmExamPacket(
  courseId: string,
  assignmentId: number,
  packetId: number,
  expectedMatchVersion?: number,
): Promise<ExamPacketMatch> {
  return apiFetch<ExamPacketMatch>(
    `${packetsBase(courseId, assignmentId)}/${packetId}/unconfirm/`,
    {
      method: "POST",
      body: JSON.stringify({ expected_match_version: expectedMatchVersion }),
    },
  );
}

export function getIdentityCorrectionPreview(
  courseId: string,
  assignmentId: number,
  packetId: number,
  enrollmentId: number,
): Promise<IdentityCorrectionPreview> {
  const qs = new URLSearchParams({ enrollment_id: String(enrollmentId) });
  return apiFetch<IdentityCorrectionPreview>(
    `${packetsBase(courseId, assignmentId)}/${packetId}/identity-correction/?${qs}`,
  );
}

export function correctPacketIdentity(
  courseId: string,
  assignmentId: number,
  packetId: number,
  input: {
    enrollmentId: number;
    expectedMatchVersion: number;
    acknowledgeTargetWork?: boolean;
  },
): Promise<IdentityCorrectionResult> {
  return apiFetch<IdentityCorrectionResult>(
    `${packetsBase(courseId, assignmentId)}/${packetId}/identity-correction/`,
    {
      method: "POST",
      body: JSON.stringify({
        enrollment_id: input.enrollmentId,
        expected_match_version: input.expectedMatchVersion,
        acknowledge_target_work: input.acknowledgeTargetWork ?? false,
      }),
    },
  );
}

export function bulkExamMatch(
  courseId: string,
  assignmentId: number,
  items: BulkMatchItem[],
): Promise<BulkMatchResponse> {
  return apiFetch<BulkMatchResponse>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/exam-match-bulk/`,
    { method: "POST", body: JSON.stringify({ items }) },
  );
}

export function examPacketFileUrl(
  courseId: string,
  assignmentId: number,
  packetId: number,
  ink: InkVariant = "",
): string {
  const base = `${packetsBase(courseId, assignmentId)}/${packetId}/file/`;
  const raw = ink ? `${base}?ink=${ink}` : base;
  return withObserverParam(raw);
}

export function runExamOcr(
  courseId: string,
  assignmentId: number,
): Promise<Job> {
  return apiFetch<Job>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/exam-ocr/`,
    { method: "POST" },
  );
}

export function getPacketMatchSuggestion(
  courseId: string,
  assignmentId: number,
  packetId: number,
): Promise<PacketMatchSuggestion> {
  return apiFetch<PacketMatchSuggestion>(
    `${packetsBase(courseId, assignmentId)}/${packetId}/match-suggestion/`,
  );
}

export function examPacketCrops(
  courseId: string,
  assignmentId: number,
  packetId: number,
  ink: InkVariant = "",
): Promise<{ crops: IdentityCrop[] }> {
  const base = `${packetsBase(courseId, assignmentId)}/${packetId}/crops/`;
  return apiFetch<{ crops: IdentityCrop[] }>(
    ink ? `${base}?ink=${ink}` : base,
  );
}

// --- Assignment outline (P04-02) -----------------------------------------

export type Outline =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/outline/"]["get"]["responses"][200]["content"]["application/json"];

export type OutlineQuestion = Outline["questions"][number];
export type OutlineSummary = Outline["summary"];
export type OutlineQuestionCreate = components["schemas"]["QuestionCreate"];
export type OutlineQuestionUpdate = components["schemas"]["PatchedQuestionUpdate"];

function outlineBase(courseId: string, assignmentId: number): string {
  return `/api/v1/courses/${courseId}/assignments/${assignmentId}/outline`;
}

export function getOutline(courseId: string, assignmentId: number): Promise<Outline> {
  return apiFetch<Outline>(`${outlineBase(courseId, assignmentId)}/`);
}

export function createOutlineQuestion(
  courseId: string,
  assignmentId: number,
  body: OutlineQuestionCreate,
): Promise<Outline> {
  return apiFetch<Outline>(`${outlineBase(courseId, assignmentId)}/questions/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateOutlineQuestion(
  courseId: string,
  assignmentId: number,
  questionId: number,
  body: OutlineQuestionUpdate,
): Promise<Outline> {
  return apiFetch<Outline>(
    `${outlineBase(courseId, assignmentId)}/questions/${questionId}/`,
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

export function deleteOutlineQuestion(
  courseId: string,
  assignmentId: number,
  questionId: number,
  confirmSubtree = false,
): Promise<Outline> {
  const query = confirmSubtree ? "?confirm_subtree=true" : "";
  return apiFetch<Outline>(
    `${outlineBase(courseId, assignmentId)}/questions/${questionId}/${query}`,
    { method: "DELETE" },
  );
}

export function publishOutline(
  courseId: string,
  assignmentId: number,
): Promise<Outline> {
  return apiFetch<Outline>(`${outlineBase(courseId, assignmentId)}/publish/`, {
    method: "POST",
  });
}

export function unpublishOutline(
  courseId: string,
  assignmentId: number,
): Promise<Outline> {
  return apiFetch<Outline>(`${outlineBase(courseId, assignmentId)}/publish/`, {
    method: "DELETE",
  });
}


// --- Leaf rubric configuration (P05-01) ------------------------------------

export type Rubric =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/outline/questions/{question_id}/rubric/"]["get"]["responses"][200]["content"]["application/json"];

export type RubricEntry = Rubric["entries"][number];
export type RubricConfigUpdate = components["schemas"]["PatchedRubricConfigUpdate"];
export type RubricEntryCreate = components["schemas"]["RubricEntryCreate"];
export type RubricEntryUpdate = components["schemas"]["PatchedRubricEntryUpdate"];

function rubricBase(
  courseId: string,
  assignmentId: number,
  questionId: number,
): string {
  return `${outlineBase(courseId, assignmentId)}/questions/${questionId}/rubric`;
}

export function getRubric(
  courseId: string,
  assignmentId: number,
  questionId: number,
): Promise<Rubric> {
  return apiFetch<Rubric>(`${rubricBase(courseId, assignmentId, questionId)}/`);
}

export function updateRubricConfig(
  courseId: string,
  assignmentId: number,
  questionId: number,
  body: RubricConfigUpdate,
): Promise<Rubric> {
  return apiFetch<Rubric>(`${rubricBase(courseId, assignmentId, questionId)}/`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function createRubricEntry(
  courseId: string,
  assignmentId: number,
  questionId: number,
  body: RubricEntryCreate,
): Promise<Rubric> {
  return apiFetch<Rubric>(`${rubricBase(courseId, assignmentId, questionId)}/entries/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateRubricEntry(
  courseId: string,
  assignmentId: number,
  questionId: number,
  entryId: number,
  body: RubricEntryUpdate,
): Promise<Rubric> {
  return apiFetch<Rubric>(
    `${rubricBase(courseId, assignmentId, questionId)}/entries/${entryId}/`,
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

export type RubricCopyRequest = components["schemas"]["RubricCopy"];

export function copyRubric(
  courseId: string,
  assignmentId: number,
  questionId: number,
  body: RubricCopyRequest,
): Promise<Rubric> {
  return apiFetch<Rubric>(`${rubricBase(courseId, assignmentId, questionId)}/copy/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function deleteRubricEntry(
  courseId: string,
  assignmentId: number,
  questionId: number,
  entryId: number,
  confirmSubtree = false,
): Promise<Rubric> {
  const query = confirmSubtree ? "?confirm_subtree=true" : "";
  return apiFetch<Rubric>(
    `${rubricBase(courseId, assignmentId, questionId)}/entries/${entryId}/${query}`,
    { method: "DELETE" },
  );
}

// --- Grading score preview (P06-01) ---------------------------------------

export type ScorePreview =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/score-preview/"]["post"]["responses"][200]["content"]["application/json"];
export type ScorePreviewRequest = components["schemas"]["ScorePreviewRequest"];

export function previewScore(
  courseId: string,
  assignmentId: number,
  body: ScorePreviewRequest,
): Promise<ScorePreview> {
  return apiFetch<ScorePreview>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/score-preview/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

// --- Grading result saves (P06-02) ----------------------------------------

export type GradingResult =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/results/{result_id}/"]["patch"]["responses"][200]["content"]["application/json"];
export type GradingResultCreate = components["schemas"]["GradingResultCreate"];
export type GradingResultUpdate = components["schemas"]["GradingResultUpdate"];

export function createGradingResult(
  courseId: string,
  assignmentId: number,
  body: GradingResultCreate,
): Promise<GradingResult> {
  return apiFetch<GradingResult>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/results/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

export function updateGradingResult(
  courseId: string,
  assignmentId: number,
  resultId: number,
  body: GradingResultUpdate,
): Promise<GradingResult> {
  return apiFetch<GradingResult>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/results/${resultId}/`,
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

export type GradingResultConflict =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/results/{result_id}/"]["patch"]["responses"][409]["content"]["application/json"];
export type ResultHistoryEntry =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/results/{result_id}/history/"]["get"]["responses"][200]["content"]["application/json"][number];

export function getResultHistory(
  courseId: string,
  assignmentId: number,
  resultId: number,
): Promise<ResultHistoryEntry[]> {
  return apiFetch<ResultHistoryEntry[]>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/results/${resultId}/history/`,
  );
}

// --- Grading eligibility, acknowledgment, exclusion, progress (P06-03) -----

export type GradingProgress =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/progress/"]["get"]["responses"][200]["content"]["application/json"];
export type SubmissionState =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/submissions/{submission_id}/exclusion/"]["post"]["responses"][200]["content"]["application/json"];

export function getGradingProgress(
  courseId: string,
  assignmentId: number,
): Promise<GradingProgress> {
  return apiFetch<GradingProgress>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/progress/`,
  );
}

export type GradingQueue =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/queue/"]["get"]["responses"][200]["content"]["application/json"];

export function getGradingQueue(
  courseId: string,
  assignmentId: number,
): Promise<GradingQueue> {
  return apiFetch<GradingQueue>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/queue/`,
  );
}

export function acknowledgeAttempt(
  courseId: string,
  assignmentId: number,
  submissionId: number,
): Promise<SubmissionState> {
  return apiFetch<SubmissionState>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/submissions/${submissionId}/acknowledge-attempt/`,
    { method: "POST" },
  );
}

export function excludeSubmission(
  courseId: string,
  assignmentId: number,
  submissionId: number,
  reason: string,
): Promise<SubmissionState> {
  return apiFetch<SubmissionState>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/submissions/${submissionId}/exclusion/`,
    { method: "POST", body: JSON.stringify({ reason }) },
  );
}

export function reinstateSubmission(
  courseId: string,
  assignmentId: number,
  submissionId: number,
): Promise<SubmissionState> {
  return apiFetch<SubmissionState>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/submissions/${submissionId}/exclusion/`,
    { method: "DELETE" },
  );
}

// --- Grading workspace viewer state (P07-01) -------------------------------

export type GradingWorkspace =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/versions/{version_id}/workspace/"]["get"]["responses"][200]["content"]["application/json"];
export type ViewerStateResponse =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/versions/{version_id}/view/"]["put"]["responses"][200]["content"]["application/json"];
export type ViewerStateRequest =
  components["schemas"]["ViewerState"];
export type FileRotationResponse =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/files/{file_id}/rotation/"]["put"]["responses"][200]["content"]["application/json"];

export function getGradingWorkspace(
  courseId: string,
  assignmentId: number,
  versionId: number,
): Promise<GradingWorkspace> {
  return apiFetch<GradingWorkspace>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/versions/${versionId}/workspace/`,
  );
}

export function getViewerState(
  courseId: string,
  assignmentId: number,
  versionId: number,
  questionId: number,
): Promise<ViewerStateResponse> {
  return apiFetch<ViewerStateResponse>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/versions/${versionId}/view/?question_id=${questionId}`,
  );
}

export function saveViewerState(
  courseId: string,
  assignmentId: number,
  versionId: number,
  body: ViewerStateRequest,
): Promise<ViewerStateResponse> {
  return apiFetch<ViewerStateResponse>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/versions/${versionId}/view/`,
    { method: "PUT", body: JSON.stringify(body) },
  );
}

export function getFileRotation(
  courseId: string,
  assignmentId: number,
  fileId: number,
): Promise<FileRotationResponse> {
  return apiFetch<FileRotationResponse>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/files/${fileId}/rotation/`,
  );
}

export function saveFileRotation(
  courseId: string,
  assignmentId: number,
  fileId: number,
  rotation: 0 | 90 | 180 | 270,
): Promise<FileRotationResponse> {
  return apiFetch<FileRotationResponse>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/files/${fileId}/rotation/`,
    { method: "PUT", body: JSON.stringify({ rotation }) },
  );
}

export type GradingVersionSelectionsResponse =
  components["schemas"]["GradingVersionSelectionsResponse"];

/** Staff: override one leaf question's page selection from the grading
 * workspace (P23-01, ADR 0074). */
export function putGradingVersionSelection(
  courseId: string,
  assignmentId: number,
  versionId: number,
  questionId: number,
  pages: number[],
): Promise<GradingVersionSelectionsResponse> {
  return apiFetch<GradingVersionSelectionsResponse>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/versions/${versionId}/selections/`,
    { method: "PUT", body: JSON.stringify({ question_id: questionId, pages }) },
  );
}

// --- Grading controls: result lookup + comment suggestions (P07-02) --------

export type VersionResult =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/versions/{version_id}/results/"]["get"]["responses"][200]["content"]["application/json"];
export type SavedCommentSuggestion =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/questions/{question_id}/comments/"]["get"]["responses"][200]["content"]["application/json"][number];

export function getVersionResult(
  courseId: string,
  assignmentId: number,
  versionId: number,
  questionId: number,
): Promise<VersionResult> {
  return apiFetch<VersionResult>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/versions/${versionId}/results/?question_id=${questionId}`,
  );
}

// --- Grading status matrix + advisory navigation (P08-01) -----------------

export type GradingMatrix =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/matrix/"]["get"]["responses"][200]["content"]["application/json"];
export type MatrixRow = GradingMatrix["results"][number];
export type NextUngraded =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/next-ungraded/"]["get"]["responses"][200]["content"]["application/json"];

export type MatrixStateFilter =
  | "all"
  | "submitted"
  | "missing"
  | "excluded"
  | "import_failed"
  | "pending_replacement";
export type MatrixResultFilter = "all" | "draft" | "graded" | "ungraded" | "complete";
export type MatrixSort =
  | StudentNameSort
  | `status_${"asc" | "desc"}`
  | `question_${number}_${"asc" | "desc"}`;

export function getGradingMatrix(
  courseId: string,
  assignmentId: number,
  params: {
    state?: MatrixStateFilter;
    result_status?: MatrixResultFilter;
    search?: string;
    sort?: MatrixSort;
    page?: number;
    page_size?: number;
  } = {},
): Promise<GradingMatrix> {
  const qs = new URLSearchParams();
  if (params.state && params.state !== "all") qs.set("state", params.state);
  if (params.result_status && params.result_status !== "all")
    qs.set("result_status", params.result_status);
  if (params.search?.trim()) qs.set("search", params.search.trim());
  if (params.sort && params.sort !== "first_last_asc") qs.set("sort", params.sort);
  if (params.page && params.page > 1) qs.set("page", String(params.page));
  if (params.page_size) qs.set("page_size", String(params.page_size));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<GradingMatrix>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/matrix/${suffix}`,
  );
}

export function getNextUngraded(
  courseId: string,
  assignmentId: number,
  questionId?: number,
  afterVersionId?: number,
): Promise<NextUngraded> {
  const qs = new URLSearchParams();
  if (questionId) qs.set("question_id", String(questionId));
  if (afterVersionId) qs.set("after_version_id", String(afterVersionId));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return apiFetch<NextUngraded>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/next-ungraded/${suffix}`,
  );
}

export type GradingClaim =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/claims/"]["post"]["responses"][200]["content"]["application/json"];

export function acquireGradingClaim(
  courseId: string,
  assignmentId: number,
  submissionVersionId: number,
  questionId: number,
): Promise<GradingClaim | null> {
  return apiFetch<GradingClaim | null>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/claims/`,
    {
      method: "POST",
      body: JSON.stringify({
        submission_version_id: submissionVersionId,
        question_id: questionId,
      }),
    },
  );
}

// --- Review totals/statistics + CSV (P09-01) -------------------------------

export type ReviewTotals =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/grading/review/"]["get"]["responses"][200]["content"]["application/json"];

export function getReviewTotals(
  courseId: string,
  assignmentId: number,
): Promise<ReviewTotals> {
  return apiFetch<ReviewTotals>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/review/`,
  );
}

export function reviewExportUrl(courseId: string, assignmentId: number): string {
  return `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/review/export/`;
}

export function gradebookExportUrl(
  courseId: string,
  assignmentId: number,
): string {
  return `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/review/gradebook-export/`;
}

// --- Review approval + export preview (P09-02) ------------------------------

export type ReviewApproval = components["schemas"]["ReviewApproval"];
export type ReviewApprovalState =
  components["schemas"]["ReviewApprovalState"];
export type ExportPreview = components["schemas"]["ExportPreview"];

export function getReviewApprovalState(
  courseId: string,
  assignmentId: number,
): Promise<ReviewApprovalState> {
  return apiFetch<ReviewApprovalState>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/review/approval/`,
  );
}

export function approveReview(
  courseId: string,
  assignmentId: number,
): Promise<ReviewApproval> {
  return apiFetch<ReviewApproval>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/review/approve/`,
    { method: "POST" },
  );
}

export function getExportPreview(
  courseId: string,
  assignmentId: number,
): Promise<ExportPreview> {
  return apiFetch<ExportPreview>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/review/export-preview/`,
  );
}

// --- Exam grade release to learners (ADR 0070) -------------------------------

export function getGradeRelease(
  courseId: string,
  assignmentId: number,
): Promise<GradeRelease> {
  return apiFetch<GradeRelease>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/release/`,
  );
}

export function releaseExamGrades(
  courseId: string,
  assignmentId: number,
): Promise<GradeRelease> {
  return apiFetch<GradeRelease>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/release/`,
    { method: "POST" },
  );
}

// --- Controlled grade export (P09-04) ----------------------------------------

export type GradeExportBatch = components["schemas"]["ExportBatch"];
export type GradeExportBatchDetail =
  components["schemas"]["ExportBatchDetail"];

export function getGradeExports(
  courseId: string,
  assignmentId: number,
): Promise<GradeExportBatch[]> {
  return apiFetch<GradeExportBatch[]>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/export/`,
  );
}

export function startGradeExport(
  courseId: string,
  assignmentId: number,
): Promise<GradeExportBatch> {
  return apiFetch<GradeExportBatch>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/export/`,
    { method: "POST" },
  );
}

export function getGradeExport(
  courseId: string,
  assignmentId: number,
  batchId: number,
): Promise<GradeExportBatchDetail> {
  return apiFetch<GradeExportBatchDetail>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/export/${batchId}/`,
  );
}

export function reconcileGradeExport(
  courseId: string,
  assignmentId: number,
  batchId: number,
): Promise<GradeExportBatchDetail> {
  return apiFetch<GradeExportBatchDetail>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/export/${batchId}/reconcile/`,
    { method: "POST" },
  );
}

export function retryGradeExport(
  courseId: string,
  assignmentId: number,
  batchId: number,
): Promise<GradeExportBatch> {
  return apiFetch<GradeExportBatch>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/export/${batchId}/retry/`,
    { method: "POST" },
  );
}

export function getQuestionComments(
  courseId: string,
  assignmentId: number,
  questionId: number,
): Promise<SavedCommentSuggestion[]> {
  return apiFetch<SavedCommentSuggestion[]>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/questions/${questionId}/comments/`,
  );
}

// --- Student registration + course joins + learner identity (ADR 0038) ----

export type StudentRegistrationCreate =
  components["schemas"]["StudentRegistrationCreate"];
export type RegistrationSubmitResponse =
  paths["/api/v1/registrations/"]["post"]["responses"][201]["content"]["application/json"];

export type CourseJoinRequest = components["schemas"]["CourseJoinRequest"];
export type CourseJoinRequestListResponse =
  paths["/api/v1/courses/{course_id}/registrations/"]["get"]["responses"][200]["content"]["application/json"];

export type LearnerEnrollment = components["schemas"]["LearnerEnrollment"];
export type LearnerEnrollmentListResponse =
  paths["/api/v1/learner/enrollments/"]["get"]["responses"][200]["content"]["application/json"];

export type LearnerRegistration =
  paths["/api/v1/learner/registration/"]["get"]["responses"][200]["content"]["application/json"];
export type LearnerCourseLink = components["schemas"]["LearnerCourseLink"];

// --- Course join invites ----------------------------------------------------

/** Invite metadata plus the current join code, decrypted server-side for
 * instructors (ADR 0059). `token`/`invite_path` are null only when the
 * stored ciphertext cannot be decrypted (e.g. key loss). */
export type CourseInvite = components["schemas"]["CourseInvite"];
export type CourseInviteCreate = components["schemas"]["CourseInviteCreate"];
export type PatchedCourseInviteUpdate =
  components["schemas"]["PatchedCourseInviteUpdate"];
export type JoinInviteInfo = components["schemas"]["InviteInfo"];
export type JoinSubmitResponse =
  paths["/api/v1/invites/{token}/join/"]["post"]["responses"][201]["content"]["application/json"];

/** Create/rotate response: same invite shape as the detail read. */
export type CourseInviteWithToken = components["schemas"]["CourseInviteToken"];

/**
 * Public student-account self-registration for course access. The 201
 * response is uniform whether the email is new or already registered — the UI
 * must not infer account existence from it (ADR 0038).
 */
export function submitStudentRegistration(
  body: StudentRegistrationCreate,
): Promise<RegistrationSubmitResponse> {
  return apiFetch<RegistrationSubmitResponse>("/api/v1/registrations/", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/** Fetch every course join-request page; the API paginates at 50 rows. */
export async function listAllCourseJoinRequests(
  courseId: string,
): Promise<CourseJoinRequest[]> {
  const all: CourseJoinRequest[] = [];
  let url: string | null = `/api/v1/courses/${courseId}/registrations/`;
  while (url) {
    const page: CourseJoinRequestListResponse =
      await apiFetch<CourseJoinRequestListResponse>(url);
    all.push(...page.results);
    const next = page.next;
    url = next
      ? `${new URL(next, window.location.origin).pathname}${new URL(next, window.location.origin).search}`
      : null;
  }
  return all;
}

function joinRequestActionUrl(
  courseId: string,
  joinRequestId: string,
  action: "approve" | "reject" | "revoke",
): string {
  return `/api/v1/courses/${courseId}/registrations/${joinRequestId}/${action}/`;
}

/** Approve a pending join request. Pass a roster ``enrollmentId`` for
 * LMS-linked courses; omit it for disconnected courses, where approval
 * creates a CornMark-native enrollment (ADR 0109). */
export function approveCourseJoinRequest(
  courseId: string,
  joinRequestId: string,
  enrollmentId?: number | null,
): Promise<CourseJoinRequest> {
  const body: { enrollment_id?: number } = {};
  if (enrollmentId !== undefined && enrollmentId !== null) {
    body.enrollment_id = enrollmentId;
  }
  return apiFetch<CourseJoinRequest>(
    joinRequestActionUrl(courseId, joinRequestId, "approve"),
    { method: "POST", body: JSON.stringify(body) },
  );
}

export function rejectCourseJoinRequest(
  courseId: string,
  joinRequestId: string,
): Promise<CourseJoinRequest> {
  return apiFetch<CourseJoinRequest>(
    joinRequestActionUrl(courseId, joinRequestId, "reject"),
    { method: "POST" },
  );
}

export function revokeCourseJoinRequest(
  courseId: string,
  joinRequestId: string,
): Promise<CourseJoinRequest> {
  return apiFetch<CourseJoinRequest>(
    joinRequestActionUrl(courseId, joinRequestId, "revoke"),
    { method: "POST" },
  );
}

// --- Course join invites (public token + instructor management) --------------

/** Public invite landing info; unknown/disabled tokens return 404. */
export function getJoinInviteInfo(token: string): Promise<JoinInviteInfo> {
  return apiFetch<JoinInviteInfo>(`/api/v1/invites/${encodeURIComponent(token)}/`);
}

/**
 * Join submission body (ADR 0110): the claimed institutional student ID is
 * required on every join. Anonymous callers also send registration
 * credentials; authenticated callers send ``student_id`` only — the
 * session identity supplies the rest (extra credential fields are
 * ignored server-side).
 */
export type JoinRequestBody = { student_id: string } & Partial<
  Pick<StudentRegistrationCreate, "email" | "name" | "password">
>;

/**
 * Submit a course join request against an invite token.
 */
export function joinCourseViaInvite(
  token: string,
  body: JoinRequestBody,
): Promise<JoinSubmitResponse> {
  return apiFetch<JoinSubmitResponse>(
    `/api/v1/invites/${encodeURIComponent(token)}/join/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

/** Read the course's join invite (instructor only; 404 when none exists). */
export function getCourseInvite(courseId: string): Promise<CourseInvite> {
  return apiFetch<CourseInvite>(`/api/v1/courses/${courseId}/invite/`);
}

/** Create the course's join invite; returns it with the current code. */
export function createCourseInvite(
  courseId: string,
  approvalMode: "manual" | "auto" = "manual",
): Promise<CourseInviteWithToken> {
  return apiFetch<CourseInviteWithToken>(`/api/v1/courses/${courseId}/invite/`, {
    method: "POST",
    body: JSON.stringify({ approval_mode: approvalMode }),
  });
}

export function updateCourseInvite(
  courseId: string,
  body: PatchedCourseInviteUpdate,
): Promise<CourseInvite> {
  return apiFetch<CourseInvite>(`/api/v1/courses/${courseId}/invite/`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

/** Rotate the join code; the old token dies and the new code is returned. */
export function rotateCourseInvite(courseId: string): Promise<CourseInviteWithToken> {
  return apiFetch<CourseInviteWithToken>(
    `/api/v1/courses/${courseId}/invite/rotate/`,
    { method: "POST" },
  );
}

/** Fetch every approved learner enrollment page for the signed-in learner. */
export async function listAllLearnerEnrollments(): Promise<LearnerEnrollment[]> {
  const all: LearnerEnrollment[] = [];
  let url: string | null = "/api/v1/learner/enrollments/";
  while (url) {
    const page: LearnerEnrollmentListResponse =
      await apiFetch<LearnerEnrollmentListResponse>(url);
    all.push(...page.results);
    const next = page.next;
    url = next
      ? `${new URL(next, window.location.origin).pathname}${new URL(next, window.location.origin).search}`
      : null;
  }
  return all;
}

/**
 * The signed-in user's own student registration claim — pending claims
 * included (the join page uses it to pre-fill the claimed student ID);
 * staff and unrelated accounts get a 404.
 */
export function getLearnerRegistration(): Promise<LearnerRegistration> {
  return apiFetch<LearnerRegistration>("/api/v1/learner/registration/");
}

/**
 * Cancel the signed-in learner's own pending course join request. Only a
 * pending request owned by the caller's registration can be cancelled;
 * anything else is a 404 and an already-decided request is a 409.
 */
export function cancelLearnerJoinRequest(
  joinRequestId: string,
): Promise<LearnerCourseLink> {
  return apiFetch<LearnerCourseLink>(
    `/api/v1/learner/join-requests/${joinRequestId}/cancel/`,
    { method: "POST" },
  );
}

// --- Code projects (P15-02, M5) ---------------------------------------------
// Staff surfaces (instructors AND TAs configure projects/tests/criteria);
// learners hold no CourseMember row so every endpoint 404s for them.

export type CodeProjectListItem =
  paths["/api/v1/courses/{course_id}/code-projects/"]["get"]["responses"][200]["content"]["application/json"][number];

export type CodeProject = components["schemas"]["CodeProject"];
export type CodeProjectTest = components["schemas"]["ProjectTest"];
export type ManualCriterion = components["schemas"]["ManualCriterion"];
export type ProjectTotals = components["schemas"]["ProjectTotals"];
export type ProjectVersion = components["schemas"]["ProjectVersion"];
export type ProjectVersionDetail = components["schemas"]["ProjectVersionDetail"];

export type ProjectCreateBody = components["schemas"]["ProjectCreate"];
export type ProjectUpdateBody = components["schemas"]["PatchedProjectUpdate"];
export type ProjectTestCreateBody = components["schemas"]["TestCreate"];
export type ProjectTestUpdateBody = components["schemas"]["PatchedTestUpdate"];
export type ManualCriterionCreateBody = components["schemas"]["CriterionCreate"];
export type ManualCriterionUpdateBody = components["schemas"]["PatchedCriterionUpdate"];
export type ReorderBody = components["schemas"]["Reorder"];

function projectsBase(courseId: string): string {
  return `/api/v1/courses/${courseId}/code-projects`;
}

export function listCodeProjects(courseId: string): Promise<CodeProjectListItem[]> {
  return apiFetch<CodeProjectListItem[]>(`${projectsBase(courseId)}/`);
}

export function getCodeProject(courseId: string, projectId: number): Promise<CodeProject> {
  return apiFetch<CodeProject>(`${projectsBase(courseId)}/${projectId}/`);
}

export type CodeLanguage = components["schemas"]["CodeLanguage"];

export function listCodeLanguages(courseId: string): Promise<CodeLanguage[]> {
  return apiFetch<CodeLanguage[]>(`/api/v1/courses/${courseId}/code-languages/`);
}

// LMS-metadata change prompts surfaced by course sync (ADR 0075).
export type SyncPrompt = components["schemas"]["SyncPrompt"];
export type SyncPromptResolveBody = components["schemas"]["SyncPromptResolve"];

export function listCodeProjectSyncPrompts(courseId: string): Promise<SyncPrompt[]> {
  return apiFetch<SyncPrompt[]>(`/api/v1/courses/${courseId}/code-project-sync-prompts/`);
}

export function resolveCodeProjectSyncPrompt(
  courseId: string,
  promptId: number,
  action: SyncPromptResolveBody["action"],
): Promise<SyncPrompt> {
  return apiFetch<SyncPrompt>(
    `/api/v1/courses/${courseId}/code-project-sync-prompts/${promptId}/resolve/`,
    { method: "POST", body: JSON.stringify({ action }) },
  );
}

export function createCodeProject(
  courseId: string,
  body: ProjectCreateBody,
): Promise<CodeProject> {
  return apiFetch<CodeProject>(`${projectsBase(courseId)}/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export type ProjectDuplicateBody = components["schemas"]["ProjectDuplicate"];

/** Clone another project's settings/tests into a new draft project on
 * `courseId` (the target course). */
export function duplicateCodeProject(
  courseId: string,
  body: ProjectDuplicateBody,
): Promise<CodeProject> {
  return apiFetch<CodeProject>(`${projectsBase(courseId)}/duplicate/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateCodeProject(
  courseId: string,
  projectId: number,
  body: ProjectUpdateBody,
): Promise<CodeProject> {
  return apiFetch<CodeProject>(`${projectsBase(courseId)}/${projectId}/`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deleteCodeProject(
  courseId: string,
  projectId: number,
  expectedRevision?: number,
): Promise<void> {
  return apiFetch<void>(`${projectsBase(courseId)}/${projectId}/`, {
    method: "DELETE",
    body: JSON.stringify({ expected_revision: expectedRevision }),
  });
}

export function publishCodeProject(
  courseId: string,
  projectId: number,
  expectedRevision?: number,
): Promise<CodeProject> {
  return apiFetch<CodeProject>(`${projectsBase(courseId)}/${projectId}/publish/`, {
    method: "POST",
    body: JSON.stringify({ expected_revision: expectedRevision }),
  });
}

export function unpublishCodeProject(
  courseId: string,
  projectId: number,
  expectedRevision?: number,
): Promise<CodeProject> {
  return apiFetch<CodeProject>(`${projectsBase(courseId)}/${projectId}/publish/`, {
    method: "DELETE",
    body: JSON.stringify({ expected_revision: expectedRevision }),
  });
}

export function listProjectVersions(
  courseId: string,
  projectId: number,
): Promise<ProjectVersion[]> {
  return apiFetch<ProjectVersion[]>(`${projectsBase(courseId)}/${projectId}/versions/`);
}

export function getProjectVersion(
  courseId: string,
  projectId: number,
  versionId: number,
): Promise<ProjectVersionDetail> {
  return apiFetch<ProjectVersionDetail>(
    `${projectsBase(courseId)}/${projectId}/versions/${versionId}/`,
  );
}

export function createProjectTest(
  courseId: string,
  projectId: number,
  body: ProjectTestCreateBody,
): Promise<CodeProject> {
  return apiFetch<CodeProject>(`${projectsBase(courseId)}/${projectId}/tests/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateProjectTest(
  courseId: string,
  projectId: number,
  testId: number,
  body: ProjectTestUpdateBody,
): Promise<CodeProject> {
  return apiFetch<CodeProject>(`${projectsBase(courseId)}/${projectId}/tests/${testId}/`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deleteProjectTest(
  courseId: string,
  projectId: number,
  testId: number,
  expectedRevision?: number,
): Promise<CodeProject> {
  return apiFetch<CodeProject>(`${projectsBase(courseId)}/${projectId}/tests/${testId}/`, {
    method: "DELETE",
    body: JSON.stringify({ expected_revision: expectedRevision }),
  });
}

export function reorderProjectTests(
  courseId: string,
  projectId: number,
  ids: number[],
  expectedRevision?: number,
): Promise<CodeProject> {
  const body: ReorderBody = { ids, expected_revision: expectedRevision };
  return apiFetch<CodeProject>(`${projectsBase(courseId)}/${projectId}/tests/reorder/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function createManualCriterion(
  courseId: string,
  projectId: number,
  body: ManualCriterionCreateBody,
): Promise<CodeProject> {
  return apiFetch<CodeProject>(`${projectsBase(courseId)}/${projectId}/criteria/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateManualCriterion(
  courseId: string,
  projectId: number,
  criterionId: number,
  body: ManualCriterionUpdateBody,
): Promise<CodeProject> {
  return apiFetch<CodeProject>(
    `${projectsBase(courseId)}/${projectId}/criteria/${criterionId}/`,
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

export function deleteManualCriterion(
  courseId: string,
  projectId: number,
  criterionId: number,
  expectedRevision?: number,
): Promise<CodeProject> {
  return apiFetch<CodeProject>(
    `${projectsBase(courseId)}/${projectId}/criteria/${criterionId}/`,
    { method: "DELETE", body: JSON.stringify({ expected_revision: expectedRevision }) },
  );
}

export function reorderManualCriteria(
  courseId: string,
  projectId: number,
  ids: number[],
  expectedRevision?: number,
): Promise<CodeProject> {
  const body: ReorderBody = { ids, expected_revision: expectedRevision };
  return apiFetch<CodeProject>(`${projectsBase(courseId)}/${projectId}/criteria/reorder/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

// --- Code project submissions/results/review/export (P16-02, P17-01/02) ---
// Staff attempt/results/manual-score/annotation/release/review/export
// surfaces plus the learner submit/results/annotations/files surfaces.

export type ReleaseState = components["schemas"]["ReleaseState"];
export type StaffAttempt = components["schemas"]["StaffAttempt"];
export type AttemptDebug = components["schemas"]["AttemptDebug"];
export type AttemptDebugContainer = components["schemas"]["AttemptDebugContainer"];
export type StaffAttemptResults = components["schemas"]["StaffAttemptResults"];
export type StaffCriterionScore = components["schemas"]["StaffCriterionScore"];
export type ManualScore = components["schemas"]["ManualScore"];
export type ManualScoreUpsertBody = components["schemas"]["ManualScoreUpsert"];
export type ManualScoreEntry = components["schemas"]["ManualScoreEntry"];
export type Annotation = components["schemas"]["Annotation"];
export type StudentAnnotation = components["schemas"]["StudentAnnotation"];
export type AnnotationCreateBody = components["schemas"]["AnnotationCreate"];
export type PatchedAnnotationUpdateBody = components["schemas"]["PatchedAnnotationUpdate"];
export type AnnotationEntry = components["schemas"]["AnnotationEntry"];
export type SourceFilesDocument = components["schemas"]["SourceFilesDocument"];
export type ReviewDocument = components["schemas"]["ReviewDocument"];
export type ProjectReviewStatistics = components["schemas"]["ProjectReviewStatistics"];
export type ProjectReviewDistribution = components["schemas"]["ProjectReviewDistribution"];
export type ProjectReviewItemStatistics = components["schemas"]["ProjectReviewItemStatistics"];
export type ProjectGradingMatrix = components["schemas"]["ProjectGradingMatrix"];
export type ProjectMatrixRow = components["schemas"]["ProjectMatrixRow"];
export type ProjectMatrixCriterion = components["schemas"]["ProjectMatrixCriterion"];
export type ProjectMatrixTest = components["schemas"]["ProjectMatrixTest"];
export type ProjectMatrixManualCell = components["schemas"]["ProjectMatrixManualCell"];
export type ProjectMatrixTestCell = components["schemas"]["ProjectMatrixTestCell"];
export type SelectionStudent = components["schemas"]["SelectionStudent"];
export type RegradeStatus = components["schemas"]["RegradeStatus"];
export type Approval = components["schemas"]["Approval"];
export type ProjectExportBatch = components["schemas"]["ProjectExportBatch"];
export type ProjectExportBatchDetail = components["schemas"]["ProjectExportBatchDetail"];
export type ProjectExportItem = components["schemas"]["ProjectExportItem"];
export type LearnerProject = components["schemas"]["LearnerProject"];
export type LearnerExam = components["schemas"]["LearnerExam"];
export type LearnerExamDetail = components["schemas"]["LearnerExamDetail"];
export type LearnerExamQuestion = components["schemas"]["LearnerExamQuestion"];
export type LearnerExamResult = components["schemas"]["LearnerExamResult"];
export type LearnerAttempt = components["schemas"]["LearnerAttempt"];
export type GradeRelease = components["schemas"]["GradeRelease"];
export type StudentAttemptResults = components["schemas"]["StudentAttemptResults"];
export type StudentTestResult = components["schemas"]["StudentTestResult"];
export type StudentManualEntry = components["schemas"]["StudentManualEntry"];
export type TestRun = components["schemas"]["TestRun"];

function attemptBase(courseId: string, projectId: number, attemptId: number): string {
  return `${projectsBase(courseId)}/${projectId}/attempts/${attemptId}`;
}

// --- Release (P17-01) ---

export function getProjectRelease(courseId: string, projectId: number): Promise<ReleaseState> {
  return apiFetch<ReleaseState>(`${projectsBase(courseId)}/${projectId}/release/`);
}

export function releaseProject(courseId: string, projectId: number): Promise<ReleaseState> {
  return apiFetch<ReleaseState>(`${projectsBase(courseId)}/${projectId}/release/`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

// --- Staff attempt inspection (P16-02/P17-01) ---

export function listProjectAttempts(
  courseId: string,
  projectId: number,
): Promise<StaffAttempt[]> {
  return apiFetch<StaffAttempt[]>(`${projectsBase(courseId)}/${projectId}/attempts/`);
}

/** Staff: submit a project on behalf of a roster learner (ADR 0118). */
export function submitProjectOnBehalf(
  courseId: string,
  projectId: number,
  file: File,
  enrollmentId: number,
  applyLatePenalty: boolean,
  requirements?: string,
): Promise<StaffAttempt> {
  const form = new FormData();
  form.append("file", file);
  form.append("enrollment_id", String(enrollmentId));
  form.append("apply_late_penalty", applyLatePenalty ? "true" : "false");
  if (requirements) form.append("requirements", requirements);
  return apiFetch<StaffAttempt>(
    `${projectsBase(courseId)}/${projectId}/submissions/on-behalf/`,
    { method: "POST", body: form },
  );
}

export function getProjectAttempt(
  courseId: string,
  projectId: number,
  attemptId: number,
): Promise<StaffAttempt> {
  return apiFetch<StaffAttempt>(attemptBase(courseId, projectId, attemptId) + "/");
}

export function retryProjectAttempt(
  courseId: string,
  projectId: number,
  attemptId: number,
): Promise<StaffAttempt> {
  return apiFetch<StaffAttempt>(attemptBase(courseId, projectId, attemptId) + "/retry/", {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export function getAttemptDebug(
  courseId: string,
  projectId: number,
  attemptId: number,
): Promise<AttemptDebug> {
  return apiFetch<AttemptDebug>(attemptBase(courseId, projectId, attemptId) + "/debug/");
}

export function staffAttemptSourceUrl(
  courseId: string,
  projectId: number,
  attemptId: number,
): string {
  return attemptBase(courseId, projectId, attemptId) + "/source/";
}

export function getAttemptFiles(
  courseId: string,
  projectId: number,
  attemptId: number,
): Promise<SourceFilesDocument> {
  return apiFetch<SourceFilesDocument>(attemptBase(courseId, projectId, attemptId) + "/files/");
}

export function getAttemptResults(
  courseId: string,
  projectId: number,
  attemptId: number,
  version?: number,
): Promise<StaffAttemptResults> {
  const qs = version ? `?version=${version}` : "";
  return apiFetch<StaffAttemptResults>(
    attemptBase(courseId, projectId, attemptId) + "/results/" + qs,
  );
}

export function getRunOutput(
  courseId: string,
  projectId: number,
  attemptId: number,
  runId: number,
): Promise<unknown> {
  return apiFetch<unknown>(
    `${attemptBase(courseId, projectId, attemptId)}/runs/${runId}/output/`,
  );
}

// --- Manual scores (P17-01) ---

export function listAttemptScores(
  courseId: string,
  projectId: number,
  attemptId: number,
): Promise<StaffCriterionScore[]> {
  return apiFetch<StaffCriterionScore[]>(
    attemptBase(courseId, projectId, attemptId) + "/scores/",
  );
}

export function upsertManualScore(
  courseId: string,
  projectId: number,
  attemptId: number,
  criterionKey: string,
  body: ManualScoreUpsertBody,
): Promise<ManualScore> {
  return apiFetch<ManualScore>(
    `${attemptBase(courseId, projectId, attemptId)}/scores/${criterionKey}/`,
    { method: "PUT", body: JSON.stringify(body) },
  );
}

export function getManualScoreHistory(
  courseId: string,
  projectId: number,
  attemptId: number,
  criterionKey: string,
): Promise<ManualScoreEntry[]> {
  return apiFetch<ManualScoreEntry[]>(
    `${attemptBase(courseId, projectId, attemptId)}/scores/${criterionKey}/history/`,
  );
}

// --- Source annotations (P17-01) ---

export function listAttemptAnnotations(
  courseId: string,
  projectId: number,
  attemptId: number,
): Promise<Annotation[]> {
  return apiFetch<Annotation[]>(attemptBase(courseId, projectId, attemptId) + "/annotations/");
}

export function createAttemptAnnotation(
  courseId: string,
  projectId: number,
  attemptId: number,
  body: AnnotationCreateBody,
): Promise<Annotation> {
  return apiFetch<Annotation>(attemptBase(courseId, projectId, attemptId) + "/annotations/", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateAttemptAnnotation(
  courseId: string,
  projectId: number,
  attemptId: number,
  annotationId: number,
  body: PatchedAnnotationUpdateBody,
): Promise<Annotation> {
  return apiFetch<Annotation>(
    `${attemptBase(courseId, projectId, attemptId)}/annotations/${annotationId}/`,
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

export function deleteAttemptAnnotation(
  courseId: string,
  projectId: number,
  attemptId: number,
  annotationId: number,
  expectedRevision: number,
): Promise<Annotation> {
  return apiFetch<Annotation>(
    `${attemptBase(courseId, projectId, attemptId)}/annotations/${annotationId}/`,
    { method: "DELETE", body: JSON.stringify({ expected_revision: expectedRevision }) },
  );
}

export function getAnnotationHistory(
  courseId: string,
  projectId: number,
  attemptId: number,
  annotationId: number,
): Promise<AnnotationEntry[]> {
  return apiFetch<AnnotationEntry[]>(
    `${attemptBase(courseId, projectId, attemptId)}/annotations/${annotationId}/history/`,
  );
}

// --- Grading matrix ---

export function getProjectGradingMatrix(
  courseId: string,
  projectId: number,
): Promise<ProjectGradingMatrix> {
  return apiFetch<ProjectGradingMatrix>(
    `${projectsBase(courseId)}/${projectId}/grading-matrix/`,
  );
}

// --- Review approval, regrade, export (P17-02) ---

export function getProjectReview(
  courseId: string,
  projectId: number,
): Promise<ReviewDocument> {
  return apiFetch<ReviewDocument>(`${projectsBase(courseId)}/${projectId}/review/`);
}

export function approveProjectReview(
  courseId: string,
  projectId: number,
): Promise<Approval> {
  return apiFetch<Approval>(`${projectsBase(courseId)}/${projectId}/review/approve/`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export function triggerProjectRegrade(
  courseId: string,
  projectId: number,
): Promise<RegradeStatus> {
  return apiFetch<RegradeStatus>(`${projectsBase(courseId)}/${projectId}/regrade/`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export function listProjectExports(
  courseId: string,
  projectId: number,
): Promise<ProjectExportBatch[]> {
  return apiFetch<ProjectExportBatch[]>(`${projectsBase(courseId)}/${projectId}/exports/`);
}

export function startProjectExport(
  courseId: string,
  projectId: number,
): Promise<ProjectExportBatch> {
  return apiFetch<ProjectExportBatch>(`${projectsBase(courseId)}/${projectId}/exports/`, {
    method: "POST",
    body: JSON.stringify({}),
  });
}

export function getProjectExport(
  courseId: string,
  projectId: number,
  batchId: number,
): Promise<ProjectExportBatchDetail> {
  return apiFetch<ProjectExportBatchDetail>(
    `${projectsBase(courseId)}/${projectId}/exports/${batchId}/`,
  );
}

export function reconcileProjectExport(
  courseId: string,
  projectId: number,
  batchId: number,
): Promise<ProjectExportBatchDetail> {
  return apiFetch<ProjectExportBatchDetail>(
    `${projectsBase(courseId)}/${projectId}/exports/${batchId}/reconcile/`,
    { method: "POST", body: JSON.stringify({}) },
  );
}

export function retryProjectExport(
  courseId: string,
  projectId: number,
  batchId: number,
): Promise<ProjectExportBatch> {
  return apiFetch<ProjectExportBatch>(
    `${projectsBase(courseId)}/${projectId}/exports/${batchId}/retry/`,
    { method: "POST", body: JSON.stringify({}) },
  );
}

// --- Observer access (ADR 0137) ---

export interface ObserverTarget {
  enrollment_id: number;
  student_name: string;
}

export interface ObserverCourse {
  id: string;
  name: string;
  targets: ObserverTarget[];
}

export function listObserverCourses(): Promise<ObserverCourse[]> {
  return apiFetch<ObserverCourse[]>("/api/v1/observer/courses/");
}

export interface CourseObserverGrant {
  id: string;
  user_name: string;
  user_email: string;
  source: "manual" | "provider";
  state: "active" | "inactive";
  provider_user_id: string;
  provider_name: string;
  targets: ObserverTarget[];
  last_synced_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ManualObserverResponse {
  grant: CourseObserverGrant;
  account_created: boolean;
  password_reset_queued: boolean;
}

export function listCourseObservers(courseId: string): Promise<CourseObserverGrant[]> {
  return apiFetch<CourseObserverGrant[]>(`/api/v1/courses/${courseId}/roster/observers/`);
}

export function addCourseObserver(
  courseId: string,
  data: { name: string; email: string; enrollment_ids: number[] },
): Promise<ManualObserverResponse> {
  return apiFetch<ManualObserverResponse>(`/api/v1/courses/${courseId}/roster/observers/`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function updateCourseObserver(
  courseId: string,
  grantId: string,
  enrollmentIds: number[],
): Promise<CourseObserverGrant> {
  return apiFetch<CourseObserverGrant>(`/api/v1/courses/${courseId}/roster/observers/${grantId}/`, {
    method: "PATCH",
    body: JSON.stringify({ enrollment_ids: enrollmentIds }),
  });
}

export function revokeCourseObserver(courseId: string, grantId: string): Promise<CourseObserverGrant> {
  return apiFetch<CourseObserverGrant>(`/api/v1/courses/${courseId}/roster/observers/${grantId}/`, {
    method: "DELETE",
  });
}

// --- Learner code projects (P16-02/P17-01/02) ---

function learnerProjectsBase(courseId: string): string {
  return `/api/v1/learner/courses/${courseId}/code-projects`;
}

export function listLearnerProjects(courseId: string): Promise<LearnerProject[]> {
  return apiFetch<LearnerProject[]>(`${learnerProjectsBase(courseId)}/`);
}

/** Matched exam-mapped assignments for the learner's course (ADR 0038/0125 scope). */
export function listLearnerExams(courseId: string): Promise<LearnerExam[]> {
  return apiFetch<LearnerExam[]>(`/api/v1/learner/courses/${courseId}/exams/`);
}

/** Released grade view for the learner's own matched exam work (ADR 0070/0125). */
export function getLearnerExam(
  courseId: string,
  assignmentId: number,
): Promise<LearnerExamDetail> {
  return apiFetch<LearnerExamDetail>(
    `/api/v1/learner/courses/${courseId}/exams/${assignmentId}/`,
  );
}

/** Per-page text alternative for a submission file (LA-01/LA-09) —
 * serves scanned and born-digital PDFs alike. ``status`` is the
 * extraction lifecycle: ``pending``/``none`` mean the alternative is
 * being built, ``complete`` means ``pages`` is authoritative,
 * ``failed`` means extraction could not complete. Each page carries
 * ``source``: ``embedded`` (born-digital text layer), ``ocr``
 * (recognized from the page image — imperfect, especially
 * handwriting), or ``none`` (no text recoverable — blank or
 * handwritten pages, or undecodable embedded text the pipeline
 * discarded rather than serve as garbage). */
export interface PageTextDocument {
  status: string;
  pages: { page: number; text: string; source: string }[];
}

export function getLearnerExamFilePageText(
  courseId: string,
  assignmentId: number,
  fileId: number,
): Promise<PageTextDocument> {
  return apiFetch<PageTextDocument>(
    `/api/v1/learner/courses/${courseId}/exams/${assignmentId}/files/${fileId}/page-text/`,
  );
}

export function getLearnerPdfFilePageText(
  courseId: string,
  pdfId: number,
  fileId: number,
): Promise<PageTextDocument> {
  return apiFetch<PageTextDocument>(
    `/api/v1/learner/courses/${courseId}/assignments/${pdfId}/submission/files/${fileId}/page-text/`,
  );
}

/** Staff page-text document for any submission file in a staffed course
 * (exam scans and PDF-assignment uploads share the endpoint, mirroring
 * the download URL). Under anonymous grading, scan pages whose template
 * page carries marked name/ID regions come back with empty text and
 * source "redacted" (ADR 0066). */
export function getStaffFilePageText(
  courseId: string,
  fileId: number,
): Promise<PageTextDocument> {
  return apiFetch<PageTextDocument>(
    `/api/v1/courses/${courseId}/submission-files/${fileId}/page-text/`,
  );
}

/** Same-origin URL for one of the learner's own exam files. */
export function learnerExamFileUrl(
  courseId: string,
  assignmentId: number,
  fileId: number,
  ink: InkVariant = "",
): string {
  const base = `/api/v1/learner/courses/${courseId}/exams/${assignmentId}/files/${fileId}/`;
  const raw = ink ? `${base}?ink=${ink}` : base;
  return withObserverParam(raw);
}

export function listLearnerAttempts(
  courseId: string,
  projectId: number,
): Promise<LearnerAttempt[]> {
  return apiFetch<LearnerAttempt[]>(`${learnerProjectsBase(courseId)}/${projectId}/submissions/`);
}

export function submitLearnerAttempt(
  courseId: string,
  projectId: number,
  file: File,
  requirements?: string,
  submissionKey?: string,
): Promise<LearnerAttempt> {
  const form = new FormData();
  form.append("file", file);
  if (requirements) form.append("requirements", requirements);
  if (submissionKey) form.append("submission_key", submissionKey);
  return apiFetch<LearnerAttempt>(`${learnerProjectsBase(courseId)}/${projectId}/submissions/`, {
    method: "POST",
    body: form,
  });
}

export function getLearnerAttempt(
  courseId: string,
  projectId: number,
  attemptId: number,
): Promise<LearnerAttempt> {
  return apiFetch<LearnerAttempt>(
    `${learnerProjectsBase(courseId)}/${projectId}/submissions/${attemptId}/`,
  );
}

export function getLearnerAttemptResults(
  courseId: string,
  projectId: number,
  attemptId: number,
): Promise<StudentAttemptResults> {
  return apiFetch<StudentAttemptResults>(
    `${learnerProjectsBase(courseId)}/${projectId}/submissions/${attemptId}/results/`,
  );
}

export function listLearnerAttemptAnnotations(
  courseId: string,
  projectId: number,
  attemptId: number,
): Promise<StudentAnnotation[]> {
  return apiFetch<StudentAnnotation[]>(
    `${learnerProjectsBase(courseId)}/${projectId}/submissions/${attemptId}/annotations/`,
  );
}

export function getLearnerAttemptFiles(
  courseId: string,
  projectId: number,
  attemptId: number,
): Promise<SourceFilesDocument> {
  return apiFetch<SourceFilesDocument>(
    `${learnerProjectsBase(courseId)}/${projectId}/submissions/${attemptId}/files/`,
  );
}

// --- Project groups (ADR 0064) ----------------------------------------------

export type LearnerGroupDocument = components["schemas"]["LearnerGroupDocument"];
export type LearnerGroup = components["schemas"]["LearnerGroup"];
export type GroupCandidate = components["schemas"]["GroupCandidate"];
export type StaffGroupsDocument = components["schemas"]["StaffGroupsDocument"];
export type StaffStudent = components["schemas"]["StaffStudent"];
export type AttemptGroup = components["schemas"]["AttemptGroup"];

function projectGroupsBase(courseId: string, projectId: number): string {
  return `${projectsBase(courseId)}/${projectId}/groups`;
}

function learnerGroupBase(courseId: string, projectId: number): string {
  return `${learnerProjectsBase(courseId)}/${projectId}/group`;
}

/** Learner group state + add-member candidates (404 when groups are off
 * or the caller has no approved enrollment). */
export function getLearnerProjectGroup(
  courseId: string,
  projectId: number,
): Promise<LearnerGroupDocument> {
  return apiFetch<LearnerGroupDocument>(`${learnerGroupBase(courseId, projectId)}/`);
}

/** Add a roster student to the caller's group (auto-creates it). */
export function addLearnerGroupMember(
  courseId: string,
  projectId: number,
  enrollmentId: number,
): Promise<LearnerGroupDocument> {
  return apiFetch<LearnerGroupDocument>(`${learnerGroupBase(courseId, projectId)}/members/`, {
    method: "POST",
    body: JSON.stringify({ enrollment_id: enrollmentId }),
  });
}

/** Remove another member (no self-removal) from the caller's group. */
export function removeLearnerGroupMember(
  courseId: string,
  projectId: number,
  enrollmentId: number,
): Promise<LearnerGroupDocument> {
  return apiFetch<LearnerGroupDocument>(
    `${learnerGroupBase(courseId, projectId)}/members/${enrollmentId}/`,
    { method: "DELETE" },
  );
}

/** Staff: all project groups plus the active roster with group_id. */
export function getProjectGroups(
  courseId: string,
  projectId: number,
): Promise<StaffGroupsDocument> {
  return apiFetch<StaffGroupsDocument>(`${projectGroupsBase(courseId, projectId)}/`);
}

/** Staff: create a group with an explicit member roster. */
export function createProjectGroup(
  courseId: string,
  projectId: number,
  memberEnrollmentIds: number[],
): Promise<LearnerGroup> {
  return apiFetch<LearnerGroup>(`${projectGroupsBase(courseId, projectId)}/`, {
    method: "POST",
    body: JSON.stringify({ member_enrollment_ids: memberEnrollmentIds }),
  });
}

/** Staff: replace a group's member roster (empty roster allowed). */
export function setProjectGroupMembers(
  courseId: string,
  projectId: number,
  groupId: number,
  memberEnrollmentIds: number[],
): Promise<LearnerGroup> {
  return apiFetch<LearnerGroup>(`${projectGroupsBase(courseId, projectId)}/${groupId}/members/`, {
    method: "PUT",
    body: JSON.stringify({ member_enrollment_ids: memberEnrollmentIds }),
  });
}

/** Staff: delete a group that has no attempts. */
export function deleteProjectGroup(
  courseId: string,
  projectId: number,
  groupId: number,
): Promise<void> {
  return apiFetch<void>(`${projectGroupsBase(courseId, projectId)}/${groupId}/`, {
    method: "DELETE",
  });
}

// --- Code project extensions (ADR 0069) --------------------------------------

export type ProjectExtension = components["schemas"]["ExtensionDocument"];
export type ProjectExtensionCreateBody = components["schemas"]["ExtensionCreate"];
export type ProjectExtensionUpdateBody = components["schemas"]["PatchedExtensionUpdate"];

function projectExtensionsBase(courseId: string): string {
  return `/api/v1/courses/${courseId}/code-project-extensions`;
}

/** Staff: every code-project extension in the course (instructor + TA). */
export function listProjectExtensions(courseId: string): Promise<ProjectExtension[]> {
  return apiFetch<ProjectExtension[]>(`${projectExtensionsBase(courseId)}/`);
}

/** Instructor: grant extra attempts and/or an extended due date. */
export function createProjectExtension(
  courseId: string,
  body: ProjectExtensionCreateBody,
): Promise<ProjectExtension> {
  return apiFetch<ProjectExtension>(`${projectExtensionsBase(courseId)}/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateProjectExtension(
  courseId: string,
  extensionId: number,
  body: ProjectExtensionUpdateBody,
): Promise<ProjectExtension> {
  return apiFetch<ProjectExtension>(`${projectExtensionsBase(courseId)}/${extensionId}/`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deleteProjectExtension(
  courseId: string,
  extensionId: number,
): Promise<void> {
  return apiFetch<void>(`${projectExtensionsBase(courseId)}/${extensionId}/`, {
    method: "DELETE",
  });
}

// --- PDF-assignment + quiz extensions (ADR 0114) -----------------------------

export type PdfAssignmentExtension = components["schemas"]["PdfExtensionDocument"];
export type PdfAssignmentExtensionCreateBody = components["schemas"]["PdfExtensionCreate"];
export type PdfAssignmentExtensionUpdateBody =
  components["schemas"]["PatchedPdfExtensionUpdate"];
export type QuizExtension = components["schemas"]["QuizExtensionDocument"];
export type QuizExtensionCreateBody = components["schemas"]["QuizExtensionCreate"];
export type QuizExtensionUpdateBody = components["schemas"]["PatchedQuizExtensionUpdate"];

function pdfAssignmentExtensionsBase(courseId: string): string {
  return `/api/v1/courses/${courseId}/pdf-assignment-extensions`;
}

function quizExtensionsBase(courseId: string): string {
  return `/api/v1/courses/${courseId}/quiz-extensions`;
}

/** Staff: every PDF-assignment extension in the course (instructor + TA). */
export function listPdfAssignmentExtensions(
  courseId: string,
): Promise<PdfAssignmentExtension[]> {
  return apiFetch<PdfAssignmentExtension[]>(`${pdfAssignmentExtensionsBase(courseId)}/`);
}

/** Instructor: extend the due date for one PDF-assignment scope. */
export function createPdfAssignmentExtension(
  courseId: string,
  body: PdfAssignmentExtensionCreateBody,
): Promise<PdfAssignmentExtension> {
  return apiFetch<PdfAssignmentExtension>(`${pdfAssignmentExtensionsBase(courseId)}/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updatePdfAssignmentExtension(
  courseId: string,
  extensionId: number,
  body: PdfAssignmentExtensionUpdateBody,
): Promise<PdfAssignmentExtension> {
  return apiFetch<PdfAssignmentExtension>(
    `${pdfAssignmentExtensionsBase(courseId)}/${extensionId}/`,
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

export function deletePdfAssignmentExtension(
  courseId: string,
  extensionId: number,
): Promise<void> {
  return apiFetch<void>(`${pdfAssignmentExtensionsBase(courseId)}/${extensionId}/`, {
    method: "DELETE",
  });
}

/** Staff: every quiz extension in the course (instructor + TA). */
export function listQuizExtensions(courseId: string): Promise<QuizExtension[]> {
  return apiFetch<QuizExtension[]>(`${quizExtensionsBase(courseId)}/`);
}

/** Instructor: extend the due date for one quiz learner. */
export function createQuizExtension(
  courseId: string,
  body: QuizExtensionCreateBody,
): Promise<QuizExtension> {
  return apiFetch<QuizExtension>(`${quizExtensionsBase(courseId)}/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateQuizExtension(
  courseId: string,
  extensionId: number,
  body: QuizExtensionUpdateBody,
): Promise<QuizExtension> {
  return apiFetch<QuizExtension>(`${quizExtensionsBase(courseId)}/${extensionId}/`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deleteQuizExtension(courseId: string, extensionId: number): Promise<void> {
  return apiFetch<void>(`${quizExtensionsBase(courseId)}/${extensionId}/`, {
    method: "DELETE",
  });
}

// --- Similar-answer grouping (P12-02) --------------------------------------

const answerQuestionBase = (courseId: string, assignmentId: number, questionId: number) =>
  `/api/v1/courses/${courseId}/assignments/${assignmentId}/answer-questions/${questionId}`;

const answerRunBase = (courseId: string, assignmentId: number, runId: number) =>
  `/api/v1/courses/${courseId}/assignments/${assignmentId}/answer-group-runs/${runId}`;

export type AnswerQuestionConfig =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/answer-questions/{question_id}/config/"]["get"]["responses"][200]["content"]["application/json"];

export type AnswerConfigUpdate =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/answer-questions/{question_id}/config/"]["put"]["requestBody"]["content"]["application/json"];

export type AnswerGroupRun =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/answer-group-runs/{run_id}/"]["get"]["responses"][200]["content"]["application/json"];

export type AnswerGroupRunListResponse =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/answer-questions/{question_id}/runs/"]["get"]["responses"][200]["content"]["application/json"];

export type AnswerGroupListResponse =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/answer-group-runs/{run_id}/groups/"]["get"]["responses"][200]["content"]["application/json"];

export type AnswerRecognitionListResponse =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/answer-group-runs/{run_id}/answers/"]["get"]["responses"][200]["content"]["application/json"];

export type AnswerGroup = AnswerGroupListResponse["results"][number];
export type AnswerGroupMember = AnswerGroup["members"][number];
export type AnswerRecognition = AnswerRecognitionListResponse["results"][number];
export type AnswerStatus = AnswerRecognition["status"];

export function getAnswerQuestionConfig(
  courseId: string,
  assignmentId: number,
  questionId: number,
): Promise<AnswerQuestionConfig> {
  return apiFetch<AnswerQuestionConfig>(
    `${answerQuestionBase(courseId, assignmentId, questionId)}/config/`,
  );
}

export function updateAnswerQuestionConfig(
  courseId: string,
  assignmentId: number,
  questionId: number,
  body: AnswerConfigUpdate,
): Promise<AnswerQuestionConfig> {
  return apiFetch<AnswerQuestionConfig>(
    `${answerQuestionBase(courseId, assignmentId, questionId)}/config/`,
    { method: "PUT", body: JSON.stringify(body) },
  );
}

export interface AnswerOptionRegion {
  rect: number[];
  [key: string]: unknown;
}

export interface AnswerOptionRegionsDetectResponse {
  regions: AnswerOptionRegion[];
  options: string[];
  detected_options: number;
}

/** Blank-template question-region render backing the MC region editor. */
export function answerRegionPreviewUrl(
  courseId: string,
  assignmentId: number,
  questionId: number,
): string {
  return `${answerQuestionBase(courseId, assignmentId, questionId)}/region-preview/`;
}

/** Auto-detect candidate option mark-regions and identifiers (suggestions only). */
export function detectAnswerOptionRegions(
  courseId: string,
  assignmentId: number,
  questionId: number,
): Promise<AnswerOptionRegionsDetectResponse> {
  return apiFetch<AnswerOptionRegionsDetectResponse>(
    `${answerQuestionBase(courseId, assignmentId, questionId)}/detect-option-regions/`,
    { method: "POST" },
  );
}

export function listAnswerGroupRuns(
  courseId: string,
  assignmentId: number,
  questionId: number,
): Promise<AnswerGroupRunListResponse> {
  return apiFetch<AnswerGroupRunListResponse>(
    `${answerQuestionBase(courseId, assignmentId, questionId)}/runs/`,
  );
}

export function startAnswerGroupRun(
  courseId: string,
  assignmentId: number,
  questionId: number,
): Promise<AnswerGroupRun> {
  return apiFetch<AnswerGroupRun>(
    `${answerQuestionBase(courseId, assignmentId, questionId)}/runs/`,
    { method: "POST" },
  );
}

export function getAnswerGroupRun(
  courseId: string,
  assignmentId: number,
  runId: number,
): Promise<AnswerGroupRun> {
  return apiFetch<AnswerGroupRun>(answerRunBase(courseId, assignmentId, runId) + "/");
}

export function cancelAnswerGroupRun(
  courseId: string,
  assignmentId: number,
  runId: number,
): Promise<AnswerGroupRun> {
  return apiFetch<AnswerGroupRun>(answerRunBase(courseId, assignmentId, runId) + "/cancel/", {
    method: "POST",
  });
}

export function retryAnswerGroupRun(
  courseId: string,
  assignmentId: number,
  runId: number,
): Promise<AnswerGroupRun> {
  return apiFetch<AnswerGroupRun>(answerRunBase(courseId, assignmentId, runId) + "/retry/", {
    method: "POST",
  });
}

export type AnswerGroupCreateBody =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/answer-group-runs/{run_id}/groups/"]["post"]["requestBody"]["content"]["application/json"];

export type AnswerGroupUpdateBody = components["schemas"]["PatchedAnswerGroupUpdate"];
export type AnswerGroupMergeBody = components["schemas"]["AnswerGroupMerge"];
export type AnswerGroupSplitBody = components["schemas"]["AnswerGroupSplit"];
export type AnswerGroupMoveBody = components["schemas"]["AnswerGroupMove"];

export function listAnswerGroups(
  courseId: string,
  assignmentId: number,
  runId: number,
): Promise<AnswerGroupListResponse> {
  return apiFetch<AnswerGroupListResponse>(answerRunBase(courseId, assignmentId, runId) + "/groups/");
}

/** Every group mutation returns the run's refreshed group list (P13-01). */
export function createAnswerGroup(
  courseId: string,
  assignmentId: number,
  runId: number,
  body: AnswerGroupCreateBody,
): Promise<AnswerGroupListResponse> {
  return apiFetch<AnswerGroupListResponse>(answerRunBase(courseId, assignmentId, runId) + "/groups/", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateAnswerGroup(
  courseId: string,
  assignmentId: number,
  runId: number,
  groupId: number,
  body: AnswerGroupUpdateBody,
): Promise<AnswerGroupListResponse> {
  return apiFetch<AnswerGroupListResponse>(
    `${answerRunBase(courseId, assignmentId, runId)}/groups/${groupId}/`,
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

/** Delete a group; its answers return to ungrouped "Other answers". */
export function deleteAnswerGroup(
  courseId: string,
  assignmentId: number,
  runId: number,
  groupId: number,
  body: { expected_revision: number },
): Promise<AnswerGroupListResponse> {
  return apiFetch<AnswerGroupListResponse>(
    `${answerRunBase(courseId, assignmentId, runId)}/groups/${groupId}/`,
    { method: "DELETE", body: JSON.stringify(body) },
  );
}

export function mergeAnswerGroups(
  courseId: string,
  assignmentId: number,
  runId: number,
  body: AnswerGroupMergeBody,
): Promise<AnswerGroupListResponse> {
  return apiFetch<AnswerGroupListResponse>(
    `${answerRunBase(courseId, assignmentId, runId)}/groups/merge/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

export function splitAnswerGroup(
  courseId: string,
  assignmentId: number,
  runId: number,
  groupId: number,
  body: AnswerGroupSplitBody,
): Promise<AnswerGroupListResponse> {
  return apiFetch<AnswerGroupListResponse>(
    `${answerRunBase(courseId, assignmentId, runId)}/groups/${groupId}/split/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

export function moveAnswerGroupMember(
  courseId: string,
  assignmentId: number,
  runId: number,
  body: AnswerGroupMoveBody,
): Promise<AnswerGroupListResponse> {
  return apiFetch<AnswerGroupListResponse>(
    `${answerRunBase(courseId, assignmentId, runId)}/answers/move/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

export function listAnswerRecognitions(
  courseId: string,
  assignmentId: number,
  runId: number,
  status?: AnswerStatus,
): Promise<AnswerRecognitionListResponse> {
  const base = answerRunBase(courseId, assignmentId, runId) + "/answers/";
  return apiFetch<AnswerRecognitionListResponse>(status ? `${base}?status=${status}` : base);
}

/** Private answer-crop image URL (session-authorized; never a public link).
 *
 * ``ink="enhance"`` requests the student-ink enhanced variant; the
 * server falls back to the plain crop when a run has no enhanced
 * variant stored. */
export function answerCropUrl(
  courseId: string,
  assignmentId: number,
  runId: number,
  versionId: number,
  ink: InkVariant = "",
): string {
  const base = `${answerRunBase(courseId, assignmentId, runId)}/answers/${versionId}/crop/`;
  const raw = ink ? `${base}?ink=${ink}` : base;
  return withObserverParam(raw);
}

// --- Group grading (P13-02) -------------------------------------------------

export type GradingGroupListResponse =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/answer-questions/{question_id}/grading-groups/"]["get"]["responses"][200]["content"]["application/json"];

export type GradingGroupPreview =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/answer-group-runs/{run_id}/groups/{group_id}/grade-preview/"]["get"]["responses"][200]["content"]["application/json"];

export type GroupGradeBody = components["schemas"]["GroupGradeApply"];

export type GroupGradeResponse =
  paths["/api/v1/courses/{course_id}/assignments/{assignment_id}/answer-group-runs/{run_id}/groups/{group_id}/grade/"]["post"]["responses"][200]["content"]["application/json"];

export type GradingGroup = GradingGroupListResponse["results"][number];
export type GradingGroupMember = GradingGroup["members"][number];

/** Finalized groups for a leaf question (grading workspace group units). */
export function listGradingGroups(
  courseId: string,
  assignmentId: number,
  questionId: number,
  versionId?: number,
): Promise<GradingGroupListResponse> {
  const base = `${answerQuestionBase(courseId, assignmentId, questionId)}/grading-groups/`;
  return apiFetch<GradingGroupListResponse>(
    versionId === undefined ? base : `${base}?version_id=${versionId}`,
  );
}

/** Affected-answers preview for one finalized group. */
export function getGroupGradePreview(
  courseId: string,
  assignmentId: number,
  runId: number,
  groupId: number,
): Promise<GradingGroupPreview> {
  return apiFetch<GradingGroupPreview>(
    `${answerRunBase(courseId, assignmentId, runId)}/groups/${groupId}/grade-preview/`,
  );
}

/** Apply one grade to every member of a finalized group (per-answer results). */
export function applyGroupGrade(
  courseId: string,
  assignmentId: number,
  runId: number,
  groupId: number,
  body: GroupGradeBody,
): Promise<GroupGradeResponse> {
  return apiFetch<GroupGradeResponse>(
    `${answerRunBase(courseId, assignmentId, runId)}/groups/${groupId}/grade/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

// --- Regrade requests (P19, ADR 0071) ---

export type ExamRegradeRequestStatus = "pending" | "upheld" | "adjusted" | "denied";

export interface ExamRegradeRequestSummary {
  id: number;
  status: ExamRegradeRequestStatus;
  reason: string;
  resolution_note: string;
  student_label: string;
  question: { id: number; title: string; scoring_mode?: string };
  version: { id: number; attempt: number };
  previous_request_id: number | null;
  resolved_by_email: string | null;
  resolved_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ExamRegradeRequestEvent {
  id: number;
  kind: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface ExamRegradeRubricItem {
  id: number;
  title: string;
  points: string | null;
  group: string | null;
  selected: boolean;
}

export interface ExamRegradeRequestTarget {
  version_id: number | null;
  version_attempt: number | null;
  result_id: number | null;
  score: string | null;
  revision: number | null;
  last_grader_email: string | null;
  rubric_items?: ExamRegradeRubricItem[];
}

export interface ExamRegradeRequestDetail extends ExamRegradeRequestSummary {
  superseded: boolean;
  target: ExamRegradeRequestTarget;
  events: ExamRegradeRequestEvent[];
}

export type ExamRegradeResolutionOutcome = "upheld" | "adjusted" | "denied";

export interface ExamRegradeRequestResolveBody {
  outcome: ExamRegradeResolutionOutcome;
  note: string;
  expected_revision?: number;
  selected_item_ids?: number[];
  adjustment?: string;
  comment?: string;
  manual_score?: string | null;
}

export function listExamRegradeRequests(
  courseId: string,
  assignmentId: number,
  status?: string,
): Promise<ExamRegradeRequestSummary[]> {
  const qs = status ? `?status=${encodeURIComponent(status)}` : "";
  return apiFetch<ExamRegradeRequestSummary[]>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/regrade-requests/${qs}`,
  );
}

export function getExamRegradeRequest(
  courseId: string,
  assignmentId: number,
  requestId: number,
): Promise<ExamRegradeRequestDetail> {
  return apiFetch<ExamRegradeRequestDetail>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/regrade-requests/${requestId}/`,
  );
}

export function resolveExamRegradeRequest(
  courseId: string,
  assignmentId: number,
  requestId: number,
  body: ExamRegradeRequestResolveBody,
): Promise<ExamRegradeRequestDetail> {
  return apiFetch<ExamRegradeRequestDetail>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/regrade-requests/${requestId}/resolve/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

export function createLearnerExamRegradeRequest(
  courseId: string,
  assignmentId: number,
  body: { question_id: number; reason: string },
): Promise<{
  id: number;
  status: string;
  reason: string;
  resolution_note: string;
  created_at: string;
  resolved_at: string | null;
}> {
  return apiFetch(
    `/api/v1/learner/courses/${courseId}/exams/${assignmentId}/regrade-requests/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

export function startGradeReexport(
  courseId: string,
  assignmentId: number,
): Promise<GradeExportBatch> {
  return apiFetch<GradeExportBatch>(
    `/api/v1/courses/${courseId}/assignments/${assignmentId}/grading/export/reexport/`,
    { method: "POST", body: JSON.stringify({}) },
  );
}

export type ProjectRegradeRequest = components["schemas"]["ProjectRegradeRequest"];
export type ProjectRegradeRequestDetail =
  components["schemas"]["ProjectRegradeRequestDetail"];
export type ProjectRegradeRequestResolveBody =
  components["schemas"]["ProjectRegradeRequestResolve"];
export type LearnerProjectRegradeRequestSummary =
  components["schemas"]["LearnerProjectRegradeRequest"];
/** Summary entries embedded in the learner results document (unlike the
 * create echo, these carry the resolving event's score delta). */
export type StudentRegradeRequestSummary =
  components["schemas"]["StudentRegradeRequestSummary"];
export type LearnerExamRegradeRequestSummary =
  components["schemas"]["LearnerExamRegradeRequestSummary"];

export function listProjectRegradeRequests(
  courseId: string,
  projectId: number,
  status?: string,
): Promise<ProjectRegradeRequest[]> {
  const qs = status ? `?status=${encodeURIComponent(status)}` : "";
  return apiFetch<ProjectRegradeRequest[]>(
    `${projectsBase(courseId)}/${projectId}/regrade-requests/${qs}`,
  );
}

export function getProjectRegradeRequest(
  courseId: string,
  projectId: number,
  requestId: number,
): Promise<ProjectRegradeRequestDetail> {
  return apiFetch<ProjectRegradeRequestDetail>(
    `${projectsBase(courseId)}/${projectId}/regrade-requests/${requestId}/`,
  );
}

export function resolveProjectRegradeRequest(
  courseId: string,
  projectId: number,
  requestId: number,
  body: ProjectRegradeRequestResolveBody,
): Promise<ProjectRegradeRequestDetail> {
  return apiFetch<ProjectRegradeRequestDetail>(
    `${projectsBase(courseId)}/${projectId}/regrade-requests/${requestId}/resolve/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

export function createLearnerAttemptRegradeRequest(
  courseId: string,
  projectId: number,
  attemptId: number,
  body: { target_kind: "test" | "criterion"; target_ref: string; reason: string },
): Promise<LearnerProjectRegradeRequestSummary> {
  return apiFetch<LearnerProjectRegradeRequestSummary>(
    `${learnerProjectsBase(courseId)}/${projectId}/submissions/${attemptId}/regrade-requests/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

export function startProjectReexport(
  courseId: string,
  projectId: number,
): Promise<ProjectExportBatch> {
  return apiFetch<ProjectExportBatch>(
    `${projectsBase(courseId)}/${projectId}/exports/reexport/`,
    { method: "POST", body: JSON.stringify({}) },
  );
}

// --- PDF assignments (M7, ADR 0073) -------------------------------------------

export type PdfAssignment = components["schemas"]["PdfAssignment"];
export type PdfAssignmentListItem = components["schemas"]["PdfAssignmentListItem"];
export type PdfAssignmentCreateBody = components["schemas"]["PdfAssignmentCreate"];
export type PdfAssignmentDuplicateBody = components["schemas"]["PdfAssignmentDuplicate"];
export type PdfAssignmentUpdateBody = components["schemas"]["PatchedPdfAssignmentUpdate"];
export type StaffSubmissionListItem = components["schemas"]["StaffSubmissionListItem"];
export type SubmissionDocument = components["schemas"]["SubmissionDocument"];
export type SubmissionVersion = components["schemas"]["SubmissionVersion"];
export type SubmissionVersionFile = components["schemas"]["SubmissionVersionFile"];

function pdfAssignmentsBase(courseId: string): string {
  return `/api/v1/courses/${courseId}/pdf-assignments`;
}

/** Staff: every PDF assignment profile in the course. */
export function listPdfAssignments(courseId: string): Promise<PdfAssignmentListItem[]> {
  return apiFetch<PdfAssignmentListItem[]>(`${pdfAssignmentsBase(courseId)}/`);
}

export function getPdfAssignment(courseId: string, pdfId: number): Promise<PdfAssignment> {
  return apiFetch<PdfAssignment>(`${pdfAssignmentsBase(courseId)}/${pdfId}/`);
}

/** Resolve a PDF-assignment profile from its underlying course assignment id.
 * Browser staff routes are assignment-centric; the staff profile API remains
 * keyed by the profile id. */
export async function getPdfAssignmentByAssignmentId(
  courseId: string,
  assignmentId: number,
): Promise<PdfAssignment> {
  const assignments = await listPdfAssignments(courseId);
  const match = assignments.find((p) => p.assignment_id === assignmentId);
  if (!match) throw new Error("Assignment not found.");
  return getPdfAssignment(courseId, match.id);
}

export function createPdfAssignment(
  courseId: string,
  body: PdfAssignmentCreateBody,
): Promise<PdfAssignment> {
  return apiFetch<PdfAssignment>(`${pdfAssignmentsBase(courseId)}/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function duplicatePdfAssignment(
  courseId: string,
  body: PdfAssignmentDuplicateBody,
): Promise<PdfAssignment> {
  return apiFetch<PdfAssignment>(`${pdfAssignmentsBase(courseId)}/duplicate/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updatePdfAssignment(
  courseId: string,
  pdfId: number,
  body: PdfAssignmentUpdateBody,
): Promise<PdfAssignment> {
  return apiFetch<PdfAssignment>(`${pdfAssignmentsBase(courseId)}/${pdfId}/`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deletePdfAssignment(
  courseId: string,
  pdfId: number,
  expectedRevision?: number,
): Promise<void> {
  return apiFetch<void>(`${pdfAssignmentsBase(courseId)}/${pdfId}/`, {
    method: "DELETE",
    body: JSON.stringify({ expected_revision: expectedRevision }),
  });
}

export function publishPdfAssignment(
  courseId: string,
  pdfId: number,
  expectedRevision: number,
): Promise<PdfAssignment> {
  return apiFetch<PdfAssignment>(`${pdfAssignmentsBase(courseId)}/${pdfId}/publish/`, {
    method: "POST",
    body: JSON.stringify({ expected_revision: expectedRevision }),
  });
}

export function unpublishPdfAssignment(
  courseId: string,
  pdfId: number,
  expectedRevision: number,
): Promise<PdfAssignment> {
  return apiFetch<PdfAssignment>(`${pdfAssignmentsBase(courseId)}/${pdfId}/unpublish/`, {
    method: "POST",
    body: JSON.stringify({ expected_revision: expectedRevision }),
  });
}

/** Staff: all PDF-assignment groups plus the active roster with group_id. */
export function getPdfAssignmentGroups(
  courseId: string,
  pdfId: number,
): Promise<StaffGroupsDocument> {
  return apiFetch<StaffGroupsDocument>(`${pdfAssignmentsBase(courseId)}/${pdfId}/groups/`);
}

export function createPdfAssignmentGroup(
  courseId: string,
  pdfId: number,
  memberEnrollmentIds: number[],
): Promise<LearnerGroup> {
  return apiFetch<LearnerGroup>(`${pdfAssignmentsBase(courseId)}/${pdfId}/groups/`, {
    method: "POST",
    body: JSON.stringify({ member_enrollment_ids: memberEnrollmentIds }),
  });
}

export function setPdfAssignmentGroupMembers(
  courseId: string,
  pdfId: number,
  groupId: number,
  memberEnrollmentIds: number[],
): Promise<LearnerGroup> {
  return apiFetch<LearnerGroup>(
    `${pdfAssignmentsBase(courseId)}/${pdfId}/groups/${groupId}/members/`,
    { method: "PUT", body: JSON.stringify({ member_enrollment_ids: memberEnrollmentIds }) },
  );
}

export function deletePdfAssignmentGroup(
  courseId: string,
  pdfId: number,
  groupId: number,
): Promise<void> {
  return apiFetch<void>(`${pdfAssignmentsBase(courseId)}/${pdfId}/groups/${groupId}/`, {
    method: "DELETE",
  });
}

// --- Fixed-length PDF templates (M9, ADR 0119) ------------------------------

export type PdfTemplate = components["schemas"]["PdfTemplate"];
export type PdfTemplateRevision = components["schemas"]["PdfTemplateRevision"];

export type PdfTemplateRegion = {
  kind: "question";
  page: number;
  rect: [number, number, number, number];
  question_id: number;
};

function pdfTemplateBase(courseId: string, pdfId: number): string {
  return `${pdfAssignmentsBase(courseId)}/${pdfId}/template`;
}

/** Staff: the fixed-length template (404 when none configured). */
export function getPdfTemplate(courseId: string, pdfId: number): Promise<PdfTemplate> {
  return apiFetch<PdfTemplate>(`${pdfTemplateBase(courseId, pdfId)}/`);
}

export function uploadPdfTemplate(
  courseId: string,
  pdfId: number,
  file: File,
): Promise<PdfTemplate> {
  const form = new FormData();
  form.append("file", file);
  return apiFetch<PdfTemplate>(`${pdfTemplateBase(courseId, pdfId)}/`, {
    method: "POST",
    body: form,
  });
}

/** PUT a new immutable revision, optionally replacing the template PDF. */
export function updatePdfTemplateRevision(
  courseId: string,
  pdfId: number,
  revisionId: number,
  body: { regions?: PdfTemplateRegion[]; settings?: { rotation_degrees?: number } },
  file?: File | null,
): Promise<PdfTemplateRevision> {
  const form = new FormData();
  if (body.regions) form.append("regions", JSON.stringify(body.regions));
  if (body.settings) form.append("settings", JSON.stringify(body.settings));
  if (file) form.append("file", file);
  return apiFetch<PdfTemplateRevision>(
    `${pdfTemplateBase(courseId, pdfId)}/revisions/${revisionId}/`,
    { method: "PUT", body: form },
  );
}

/** Same-origin URL for a rendered template page (session cookie auth). */
export function pdfTemplatePageImageUrl(
  courseId: string,
  pdfId: number,
  revisionId: number,
  page: number,
): string {
  return `${pdfTemplateBase(courseId, pdfId)}/revisions/${revisionId}/pages/${page}/render/`;
}

/** Staff download URL for the current template PDF. */
export function pdfTemplateFileUrl(courseId: string, pdfId: number): string {
  return `${pdfTemplateBase(courseId, pdfId)}/file/`;
}

/** Learner download URL for the current template PDF. */
export function learnerPdfTemplateFileUrl(courseId: string, pdfId: number): string {
  return withObserverParam(`/api/v1/learner/courses/${courseId}/assignments/${pdfId}/template/file/`);
}

/** Staff: every submission subject (individual + group) on the assignment. */
export function listPdfAssignmentSubmissions(
  courseId: string,
  pdfId: number,
): Promise<StaffSubmissionListItem[]> {
  return apiFetch<StaffSubmissionListItem[]>(
    `${pdfAssignmentsBase(courseId)}/${pdfId}/submissions/`,
  );
}

export function getPdfAssignmentSubmission(
  courseId: string,
  pdfId: number,
  submissionId: number,
): Promise<SubmissionDocument> {
  return apiFetch<SubmissionDocument>(
    `${pdfAssignmentsBase(courseId)}/${pdfId}/submissions/${submissionId}/`,
  );
}

/** Staff: upload a PDF on behalf of a roster learner (ADR 0118). */
export function submitPdfAssignmentOnBehalf(
  courseId: string,
  pdfId: number,
  file: File,
  enrollmentId: number,
  applyLatePenalty: boolean,
): Promise<SubmissionDocument> {
  const form = new FormData();
  form.append("file", file);
  form.append("enrollment_id", String(enrollmentId));
  form.append("apply_late_penalty", applyLatePenalty ? "true" : "false");
  return apiFetch<SubmissionDocument>(
    `${pdfAssignmentsBase(courseId)}/${pdfId}/submissions/on-behalf/`,
    { method: "POST", body: form },
  );
}

/** Authenticated private-file stream URL for a submission file (ADR 0018). */
export function submissionFileUrl(courseId: string, fileId: number): string {
  return `/api/v1/courses/${courseId}/submission-files/${fileId}/`;
}

// --- Learner PDF assignments (M7, ADR 0073) ------------------------------------

export type LearnerPdfAssignment = components["schemas"]["LearnerPdfAssignment"];
export type LearnerPdfAssignmentDetail =
  components["schemas"]["LearnerPdfAssignmentDetail"];
export type LearnerPdfSubmission = components["schemas"]["LearnerSubmission"];
export type LearnerPdfGroupDocument = components["schemas"]["LearnerGroupDocument"];

function learnerPdfAssignmentsBase(courseId: string): string {
  return `/api/v1/learner/courses/${courseId}/assignments`;
}

function learnerPdfGroupBase(courseId: string, pdfId: number): string {
  return `${learnerPdfAssignmentsBase(courseId)}/${pdfId}/group`;
}

/** Learner: course PDF assignments with own submission status. */
export function listLearnerPdfAssignments(
  courseId: string,
): Promise<LearnerPdfAssignment[]> {
  return apiFetch<LearnerPdfAssignment[]>(`${learnerPdfAssignmentsBase(courseId)}/`);
}

export function getLearnerPdfAssignment(
  courseId: string,
  pdfId: number,
): Promise<LearnerPdfAssignmentDetail> {
  return apiFetch<LearnerPdfAssignmentDetail>(
    `${learnerPdfAssignmentsBase(courseId)}/${pdfId}/`,
  );
}

/** Learner: upload a PDF attempt (multipart); 201 new / 200 identical replay. */
export function uploadLearnerPdfSubmission(
  courseId: string,
  pdfId: number,
  file: File,
): Promise<LearnerPdfSubmission> {
  const form = new FormData();
  form.append("file", file);
  return apiFetch<LearnerPdfSubmission>(
    `${learnerPdfAssignmentsBase(courseId)}/${pdfId}/submission/`,
    { method: "POST", body: form },
  );
}

/** Learner: group state + add-member candidates (404 when groups off). */
export function getLearnerPdfGroup(
  courseId: string,
  pdfId: number,
): Promise<LearnerPdfGroupDocument> {
  return apiFetch<LearnerPdfGroupDocument>(`${learnerPdfGroupBase(courseId, pdfId)}/`);
}

/** Learner: add a roster student to the caller's group (auto-creates it). */
export function addLearnerPdfGroupMember(
  courseId: string,
  pdfId: number,
  enrollmentId: number,
): Promise<LearnerPdfGroupDocument> {
  return apiFetch<LearnerPdfGroupDocument>(
    `${learnerPdfGroupBase(courseId, pdfId)}/members/`,
    { method: "POST", body: JSON.stringify({ enrollment_id: enrollmentId }) },
  );
}

/** Learner: remove another member (no self-removal) from the caller's group. */
export function removeLearnerPdfGroupMember(
  courseId: string,
  pdfId: number,
  enrollmentId: number,
): Promise<LearnerPdfGroupDocument> {
  return apiFetch<LearnerPdfGroupDocument>(
    `${learnerPdfGroupBase(courseId, pdfId)}/members/${enrollmentId}/`,
    { method: "DELETE" },
  );
}

/** Learner: authenticated stream URL for one file of own submission. */
export function learnerPdfSubmissionFileUrl(
  courseId: string,
  pdfId: number,
  fileId: number,
): string {
  return withObserverParam(`${learnerPdfAssignmentsBase(courseId)}/${pdfId}/submission/files/${fileId}/`);
}

// --- Question page selections (M7, ADR 0074) -----------------------------------

export type PageSelectionsDocument = components["schemas"]["PageSelectionsDocument"];
export type SelectionItem = components["schemas"]["SelectionItem"];
export type PageSelectionWriteBody = components["schemas"]["PageSelectionWrite"];

/** Learner: selections on the caller's active attempt (200 with
 * `version_id: null` when no attempt exists yet; 404 on bad scope). */
export function getLearnerPdfSelections(
  courseId: string,
  pdfId: number,
): Promise<PageSelectionsDocument> {
  return apiFetch<PageSelectionsDocument>(
    `${learnerPdfAssignmentsBase(courseId)}/${pdfId}/selections/`,
  );
}

/** Learner: set one leaf question's pages on the active attempt. */
export function putLearnerPdfSelection(
  courseId: string,
  pdfId: number,
  questionId: number,
  pages: number[],
): Promise<PageSelectionsDocument> {
  return apiFetch<PageSelectionsDocument>(
    `${learnerPdfAssignmentsBase(courseId)}/${pdfId}/selections/`,
    { method: "PUT", body: JSON.stringify({ question_id: questionId, pages }) },
  );
}

/** Staff: override one leaf question's pages on one attempt. */
export function putPdfVersionSelection(
  courseId: string,
  pdfId: number,
  submissionId: number,
  versionId: number,
  questionId: number,
  pages: number[],
): Promise<PageSelectionsDocument> {
  return apiFetch<PageSelectionsDocument>(
    `${pdfAssignmentsBase(courseId)}/${pdfId}/submissions/${submissionId}/versions/${versionId}/selections/`,
    { method: "PUT", body: JSON.stringify({ question_id: questionId, pages }) },
  );
}

// --- PDF-assignment grade release + regrade requests (ADR 0115) -----------------
//
// Mirrors the exam regrade-request surface (ADR 0071) but scoped to the
// PDF-assignment profile: staff queue/detail/resolve live under
// ``pdf-assignments/<id>/regrade-requests/`` and learner grade/dispute
// endpoints 404 until staff release grades.

export type PdfRegradeRequestStatus = ExamRegradeRequestStatus;
export type PdfRegradeResolutionOutcome = ExamRegradeResolutionOutcome;
export type PdfRegradeRequestResolveBody = ExamRegradeRequestResolveBody;

export interface PdfRegradeRequestSummary {
  id: number;
  status: PdfRegradeRequestStatus;
  reason: string;
  resolution_note: string;
  student_label: string;
  filed_by_label: string | null;
  question: { id: number; title: string; scoring_mode?: string };
  version: { id: number; attempt: number };
  previous_request_id: number | null;
  resolved_by_email: string | null;
  resolved_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface PdfRegradeRequestEvent {
  id: number;
  kind: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface PdfRegradeRequestTarget {
  version_id: number | null;
  version_attempt: number | null;
  result_id: number | null;
  score: string | null;
  revision: number | null;
  last_grader_email: string | null;
  rubric_items?: ExamRegradeRubricItem[];
}

export interface PdfRegradeRequestDetail extends PdfRegradeRequestSummary {
  superseded: boolean;
  target: PdfRegradeRequestTarget;
  events: PdfRegradeRequestEvent[];
}

export function listPdfRegradeRequests(
  courseId: string,
  pdfId: number,
  status?: string,
): Promise<PdfRegradeRequestSummary[]> {
  const qs = status ? `?status=${encodeURIComponent(status)}` : "";
  return apiFetch<PdfRegradeRequestSummary[]>(
    `${pdfAssignmentsBase(courseId)}/${pdfId}/regrade-requests/${qs}`,
  );
}

export function getPdfRegradeRequest(
  courseId: string,
  pdfId: number,
  requestId: number,
): Promise<PdfRegradeRequestDetail> {
  return apiFetch<PdfRegradeRequestDetail>(
    `${pdfAssignmentsBase(courseId)}/${pdfId}/regrade-requests/${requestId}/`,
  );
}

export function resolvePdfRegradeRequest(
  courseId: string,
  pdfId: number,
  requestId: number,
  body: PdfRegradeRequestResolveBody,
): Promise<PdfRegradeRequestDetail> {
  return apiFetch<PdfRegradeRequestDetail>(
    `${pdfAssignmentsBase(courseId)}/${pdfId}/regrade-requests/${requestId}/resolve/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

export type LearnerPdfGrades = components["schemas"]["LearnerPdfGrades"];
export type LearnerPdfGradeQuestion =
  components["schemas"]["LearnerPdfGradeQuestion"];
export type LearnerPdfResult = components["schemas"]["LearnerPdfResult"];
export type LearnerPdfRegradeRequestSummary =
  components["schemas"]["LearnerPdfRegradeRequestSummary"];
export type LearnerPdfRegradeRequest =
  components["schemas"]["LearnerPdfRegradeRequest"];

/** Learner: same-origin URL for the caller's own fixed-template answer crop. */
export function learnerPdfAnswerCropUrl(
  courseId: string,
  pdfId: number,
  questionId: number,
): string {
  return withObserverParam(`${learnerPdfAssignmentsBase(courseId)}/${pdfId}/grades/questions/${questionId}/answer-crop/`);
}

/** Learner: released per-question grade document (404 until release). */
export function getLearnerPdfGrades(
  courseId: string,
  pdfId: number,
): Promise<LearnerPdfGrades> {
  return apiFetch<LearnerPdfGrades>(
    `${learnerPdfAssignmentsBase(courseId)}/${pdfId}/grades/`,
  );
}

/** Learner: file a regrade request on one graded leaf question. */
export function createLearnerPdfRegradeRequest(
  courseId: string,
  pdfId: number,
  body: { question_id: number; reason: string },
): Promise<LearnerPdfRegradeRequest> {
  return apiFetch<LearnerPdfRegradeRequest>(
    `${learnerPdfAssignmentsBase(courseId)}/${pdfId}/regrade-requests/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

// --- Quizzes (M8, ADR 0076) ----------------------------------------------------

export type Quiz = components["schemas"]["Quiz"];
export type QuizListItem = components["schemas"]["QuizListItem"];
export type QuizCreateBody = components["schemas"]["QuizCreate"];
export type QuizDuplicateBody = components["schemas"]["QuizDuplicate"];
export type QuizUpdateBody = components["schemas"]["PatchedQuizUpdate"];
export type QuizSyncPrompt = components["schemas"]["QuizSyncPrompt"];
export type QuizSyncPromptResolveBody = components["schemas"]["QuizSyncPromptResolve"];

function quizzesBase(courseId: string): string {
  return `/api/v1/courses/${courseId}/quizzes`;
}

/** Staff: every quiz profile in the course. */
export function listQuizzes(courseId: string): Promise<QuizListItem[]> {
  return apiFetch<QuizListItem[]>(`${quizzesBase(courseId)}/`);
}

export function getQuiz(courseId: string, quizId: number): Promise<Quiz> {
  return apiFetch<Quiz>(`${quizzesBase(courseId)}/${quizId}/`);
}

/** Staff: learner-safe quiz document for preview (no attempt/keys). */
export function getQuizPreview(courseId: string, quizId: number): Promise<LearnerQuizDetail> {
  return apiFetch<LearnerQuizDetail>(`${quizzesBase(courseId)}/${quizId}/preview/`);
}

export function createQuiz(courseId: string, body: QuizCreateBody): Promise<Quiz> {
  return apiFetch<Quiz>(`${quizzesBase(courseId)}/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function duplicateQuiz(courseId: string, body: QuizDuplicateBody): Promise<Quiz> {
  return apiFetch<Quiz>(`${quizzesBase(courseId)}/duplicate/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateQuiz(
  courseId: string,
  quizId: number,
  body: QuizUpdateBody,
): Promise<Quiz> {
  return apiFetch<Quiz>(`${quizzesBase(courseId)}/${quizId}/`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function deleteQuiz(
  courseId: string,
  quizId: number,
  body: { expected_revision?: number },
): Promise<void> {
  return apiFetch<void>(`${quizzesBase(courseId)}/${quizId}/`, {
    method: "DELETE",
    body: JSON.stringify(body),
  });
}

/** Staff: pending LMS-metadata change prompts for quizzes (ADR 0076). */
export function listQuizSyncPrompts(courseId: string): Promise<QuizSyncPrompt[]> {
  return apiFetch<QuizSyncPrompt[]>(`/api/v1/courses/${courseId}/quiz-sync-prompts/`);
}

export function resolveQuizSyncPrompt(
  courseId: string,
  promptId: number,
  action: QuizSyncPromptResolveBody["action"],
): Promise<QuizSyncPrompt> {
  return apiFetch<QuizSyncPrompt>(
    `/api/v1/courses/${courseId}/quiz-sync-prompts/${promptId}/resolve/`,
    {
      method: "POST",
      body: JSON.stringify({ action }),
    },
  );
}

// --- Quiz question tree + images (P26) ---------------------------------------

export type QuizQuestionNode = components["schemas"]["QuizQuestionNode"];
export type QuestionsDocument = components["schemas"]["QuestionsDocument"];
export type QuizQuestionCreateBody = components["schemas"]["QuizQuestionCreate"];
export type QuizQuestionUpdateBody = components["schemas"]["PatchedQuizQuestionUpdate"];
export type QuizImage = components["schemas"]["QuizImage"];

function quizQuestionsBase(courseId: string, quizId: number): string {
  return `${quizzesBase(courseId)}/${quizId}/questions`;
}

/** Staff: the flat depth-first question document plus the quiz revision. */
export function getQuizQuestions(courseId: string, quizId: number): Promise<QuestionsDocument> {
  return apiFetch<QuestionsDocument>(`${quizQuestionsBase(courseId, quizId)}/`);
}

export function createQuizQuestion(
  courseId: string,
  quizId: number,
  body: QuizQuestionCreateBody,
): Promise<QuestionsDocument> {
  return apiFetch<QuestionsDocument>(`${quizQuestionsBase(courseId, quizId)}/`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function updateQuizQuestion(
  courseId: string,
  quizId: number,
  questionId: number,
  body: QuizQuestionUpdateBody,
): Promise<QuestionsDocument> {
  return apiFetch<QuestionsDocument>(
    `${quizQuestionsBase(courseId, quizId)}/${questionId}/`,
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

export function deleteQuizQuestion(
  courseId: string,
  quizId: number,
  questionId: number,
  opts: { expected_revision?: number; confirm_subtree?: boolean } = {},
): Promise<QuestionsDocument> {
  const params = new URLSearchParams();
  if (opts.expected_revision !== undefined) {
    params.set("expected_revision", String(opts.expected_revision));
  }
  if (opts.confirm_subtree) params.set("confirm_subtree", "true");
  const qs = params.toString();
  return apiFetch<QuestionsDocument>(
    `${quizQuestionsBase(courseId, quizId)}/${questionId}/${qs ? `?${qs}` : ""}`,
    { method: "DELETE" },
  );
}

export function publishQuiz(
  courseId: string,
  quizId: number,
  expectedRevision: number,
): Promise<Quiz> {
  return apiFetch<Quiz>(`${quizzesBase(courseId)}/${quizId}/publish/`, {
    method: "POST",
    body: JSON.stringify({ expected_revision: expectedRevision }),
  });
}

export function unpublishQuiz(
  courseId: string,
  quizId: number,
  expectedRevision: number,
): Promise<Quiz> {
  return apiFetch<Quiz>(`${quizzesBase(courseId)}/${quizId}/unpublish/`, {
    method: "POST",
    body: JSON.stringify({ expected_revision: expectedRevision }),
  });
}

function quizImagesBase(courseId: string, quizId: number): string {
  return `${quizzesBase(courseId)}/${quizId}/images`;
}

export function listQuizImages(courseId: string, quizId: number): Promise<{ images: QuizImage[] }> {
  return apiFetch<{ images: QuizImage[] }>(`${quizImagesBase(courseId, quizId)}/`);
}

export function uploadQuizImage(
  courseId: string,
  quizId: number,
  file: File,
): Promise<QuizImage> {
  const form = new FormData();
  form.append("file", file);
  return apiFetch<QuizImage>(`${quizImagesBase(courseId, quizId)}/`, {
    method: "POST",
    body: form,
  });
}

// --- Learner quizzes + staff attempt review (P27) ----------------------------

export type LearnerQuizSummary = components["schemas"]["LearnerQuizSummary"];
export type LearnerQuizList = components["schemas"]["LearnerQuizList"];
export type QuizLearnerDetail = components["schemas"]["QuizLearnerDetail"];
export type QuizLearnerAttempt = components["schemas"]["QuizLearnerAttempt"];
export type QuizLearnerAttemptEnvelope =
  components["schemas"]["QuizLearnerAttemptEnvelope"];
export type QuizStaffAttempt = components["schemas"]["QuizStaffAttempt"];
export type QuizStaffAttemptList = components["schemas"]["QuizStaffAttemptList"];
export type QuizReleaseState = components["schemas"]["QuizReleaseState"];

/** One response row inside a staff attempt view (no score fields). */
export interface QuizStaffResponse {
  question_id: number;
  revision: number;
  payload: Record<string, unknown>;
  file: {
    filename: string | null;
    content_type: string | null;
    size: number | null;
    url: string;
  } | null;
}

export interface QuizStaffGrade {
  state: "ungraded" | "graded" | "excluded" | string;
  points: string | null;
  max_points: string;
  source: "auto" | "manual" | string | null;
  comment: string;
  revision: number;
}

export interface QuizGradeTotals {
  earned: string;
  possible: string;
  ungraded: number;
  complete: boolean;
  /** ADR 0117: derived late-submission penalty breakdown. */
  late?: boolean;
  late_penalty?: string;
  adjusted?: string;
  late_detail?: Record<string, unknown> | null;
}

export type QuizAnswerFeedbackStatus =
  | "correct"
  | "partial"
  | "incorrect"
  | "unanswered";

interface QuizAnswerFeedbackBase {
  status: QuizAnswerFeedbackStatus;
  answered: boolean;
}

/** Staff-only per-item right/wrong markup for auto-gradable leaves. */
export type QuizStaffAnswerFeedback = QuizAnswerFeedbackBase &
  (
    | {
        question_type: "short_answer";
        details: {
          accepted: string[];
          regex_enabled: boolean;
          strip_spaces: boolean;
          lowercase: boolean;
        };
      }
    | {
        question_type: "numeric";
        details: { value: string; tolerance: string | null };
      }
    | {
        question_type: "true_false";
        details: { answer: boolean };
      }
    | {
        question_type: "multiple_choice";
        details: {
          options: { id: number; selected: boolean; correct: boolean }[];
        };
      }
    | {
        question_type: "ordering";
        details: { submitted_ids: number[]; correct_ids: number[] };
      }
    | {
        question_type: "matching";
        details: {
          pairs: {
            left_id: number;
            submitted_right: string | null;
            correct_right: string;
            correct: boolean;
          }[];
        };
      }
  );

export interface QuizStaffAttemptView
  extends Omit<
    QuizStaffAttempt,
    "responses" | "grades" | "grade_totals" | "answer_feedback"
  > {
  responses: QuizStaffResponse[];
  grades: Record<string, QuizStaffGrade>;
  grade_totals: QuizGradeTotals;
  answer_feedback: Record<string, QuizStaffAnswerFeedback>;
}

/** Learner-safe question node: no expected answers, points, or keys. */
export interface LearnerQuizQuestionOption {
  /** Opaque UUID (`public_id`); never the sequential DB id. */
  id: string;
  text: string;
}

export interface LearnerQuizMatchLeft {
  id: number;
  text: string;
}

export interface LearnerQuizQuestionNode {
  id: number;
  parent_id: number | null;
  position: number;
  title: string;
  body: string;
  kind: "leaf" | "group";
  depth: number;
  question_type: string | null;
  selection_mode: string | null;
  /** Server already shuffled options when true; display order only. */
  randomize_options: boolean;
  /** File-upload leaves: canonical tokens learners may upload (null = all). */
  allowed_file_types: string[] | null;
  options: LearnerQuizQuestionOption[];
  match_lefts: LearnerQuizMatchLeft[];
  match_rights: string[];
}

export interface LearnerQuizDetail extends Omit<QuizLearnerDetail, "questions"> {
  questions: LearnerQuizQuestionNode[];
}

/** One saved response inside a learner attempt (per-question CAS). */
export interface LearnerQuizSavedResponse {
  question_id: number;
  revision: number;
  payload: Record<string, unknown>;
  has_file: boolean;
  file_filename: string | null;
}

export interface LearnerQuizGrade {
  state: string;
  points: string | null;
  max_points: string;
  comment: string;
}

export type QuizCorrectAnswerDocument =
  | {
      question_type: "short_answer";
      accepted: string[];
      strip_spaces: boolean;
      lowercase: boolean;
      regex_enabled: boolean;
    }
  | {
      question_type: "numeric";
      value: string;
      tolerance: string | null;
    }
  | {
      question_type: "true_false";
      answer: boolean;
    }
  | {
      question_type: "multiple_choice";
      option_ids: string[];
    }
  | {
      question_type: "ordering";
      option_ids: string[];
    }
  | {
      question_type: "matching";
      matches: Record<string, string>;
    };

/** Post-release answer key for one auto-gradable leaf (ADR 0087). */
export type LearnerQuizCorrectAnswer = QuizCorrectAnswerDocument;

/**
 * Post-release per-item right/wrong markup for one auto-gradable leaf.
 * Option identifiers are `public_id` UUID strings — the same ids the
 * learner question/response documents expose (ADR 0086).
 */
export type LearnerQuizAnswerFeedback = QuizAnswerFeedbackBase &
  (
    | {
        question_type: "short_answer";
        details: {
          accepted: string[];
          regex_enabled: boolean;
          strip_spaces: boolean;
          lowercase: boolean;
        };
      }
    | {
        question_type: "numeric";
        details: { value: string; tolerance: string | null };
      }
    | {
        question_type: "true_false";
        details: { answer: boolean };
      }
    | {
        question_type: "multiple_choice";
        details: {
          options: { id: string; selected: boolean; correct: boolean }[];
        };
      }
    | {
        question_type: "ordering";
        details: { submitted_ids: string[]; correct_ids: string[] };
      }
    | {
        question_type: "matching";
        details: {
          pairs: {
            left_id: number;
            submitted_right: string | null;
            correct_right: string;
            correct: boolean;
          }[];
        };
      }
  );

export interface LearnerQuizRegradeSummary {
  id: number;
  reason: string;
  status: string;
  resolution_note: string;
  created_at: string;
  resolved_at: string | null;
  /** Present on summary payloads; absent on the create echo and null
   * unless the resolving event recorded an adjusted score. */
  score_before?: string | null;
  score_after?: string | null;
}

export interface LearnerQuizAttemptView
  extends Omit<
    QuizLearnerAttempt,
    "responses" | "grades" | "correct_answers" | "answer_feedback" | "grade_totals" | "regrade_requests"
  > {
  responses: Record<string, LearnerQuizSavedResponse>;
  released: boolean;
  grades: Record<string, LearnerQuizGrade>;
  correct_answers: Record<string, LearnerQuizCorrectAnswer>;
  answer_feedback: Record<string, LearnerQuizAnswerFeedback>;
  grade_totals: QuizGradeTotals | null;
  regrade_requests: Record<string, LearnerQuizRegradeSummary[]>;
}

export interface QuizResponseFileResult {
  question_id: number;
  revision: number;
  has_file: boolean;
  file_filename: string | null;
}

function learnerQuizzesBase(courseId: string): string {
  return `/api/v1/learner/courses/${courseId}/quizzes`;
}

function learnerQuizBase(courseId: string, quizId: number): string {
  return `${learnerQuizzesBase(courseId)}/${quizId}`;
}

/** Learner: published quizzes visible in the course. */
export function listLearnerQuizzes(courseId: string): Promise<LearnerQuizList> {
  return apiFetch<LearnerQuizList>(`${learnerQuizzesBase(courseId)}/`);
}

/** Learner: quiz detail + question tree (keys stripped server-side). */
export function getLearnerQuiz(courseId: string, quizId: number): Promise<LearnerQuizDetail> {
  return apiFetch<LearnerQuizDetail>(`${learnerQuizBase(courseId, quizId)}/`);
}

export function getLearnerQuizAttempt(
  courseId: string,
  quizId: number,
): Promise<{ attempt: LearnerQuizAttemptView | null }> {
  return apiFetch<{ attempt: LearnerQuizAttemptView | null }>(
    `${learnerQuizBase(courseId, quizId)}/attempt/`,
  );
}

export function startLearnerQuizAttempt(
  courseId: string,
  quizId: number,
): Promise<{ attempt: LearnerQuizAttemptView | null }> {
  return apiFetch<{ attempt: LearnerQuizAttemptView | null }>(
    `${learnerQuizBase(courseId, quizId)}/attempt/`,
    { method: "POST" },
  );
}

export function submitLearnerQuizAttempt(
  courseId: string,
  quizId: number,
): Promise<{ attempt: LearnerQuizAttemptView | null }> {
  return apiFetch<{ attempt: LearnerQuizAttemptView | null }>(
    `${learnerQuizBase(courseId, quizId)}/attempt/submit/`,
    { method: "POST" },
  );
}

/** Learner: autosave one leaf response (per-response CAS revision). */
export function saveLearnerQuizResponse(
  courseId: string,
  quizId: number,
  questionId: number,
  payload: Record<string, unknown>,
  expectedRevision?: number,
): Promise<{ attempt: LearnerQuizAttemptView | null }> {
  return apiFetch<{ attempt: LearnerQuizAttemptView | null }>(
    `${learnerQuizBase(courseId, quizId)}/attempt/responses/${questionId}/`,
    {
      method: "PUT",
      body: JSON.stringify({
        payload,
        ...(expectedRevision !== undefined
          ? { expected_revision: expectedRevision }
          : {}),
      }),
    },
  );
}

/** Learner: upload/replace a file-upload answer (multipart). */
export function uploadLearnerQuizResponseFile(
  courseId: string,
  quizId: number,
  questionId: number,
  file: File,
): Promise<QuizResponseFileResult> {
  const form = new FormData();
  form.append("file", file);
  return apiFetch<QuizResponseFileResult>(
    `${learnerQuizBase(courseId, quizId)}/attempt/responses/${questionId}/file/`,
    { method: "POST", body: form },
  );
}

/** Learner: clear a file-upload answer. */
export function deleteLearnerQuizResponseFile(
  courseId: string,
  quizId: number,
  questionId: number,
): Promise<QuizResponseFileResult> {
  return apiFetch<QuizResponseFileResult>(
    `${learnerQuizBase(courseId, quizId)}/attempt/responses/${questionId}/file/`,
    { method: "DELETE" },
  );
}

/** Same-origin URL for the learner's own file answer download. */
export function learnerQuizResponseFileUrl(
  courseId: string,
  quizId: number,
  questionId: number,
): string {
  return withObserverParam(`${learnerQuizBase(courseId, quizId)}/attempt/responses/${questionId}/file/download/`);
}

/** Learner: file a regrade request on one released quiz item (ADR 0085). */
export function createLearnerQuizRegradeRequest(
  courseId: string,
  quizId: number,
  body: { question_id: number; reason: string },
): Promise<LearnerQuizRegradeSummary> {
  return apiFetch<LearnerQuizRegradeSummary>(
    `${learnerQuizBase(courseId, quizId)}/regrade-requests/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

export type QuizNonAttempt = components["schemas"]["QuizNonAttempt"];
export type QuizReviewReadiness = components["schemas"]["QuizReviewReadiness"];
export type QuizStaffAttemptPagination = components["schemas"]["QuizStaffAttemptPagination"];
export type QuizSubmissionStateFilter = "all" | "submitted" | "in_progress" | "no_attempt";

export interface QuizStaffAttemptListResponse {
  attempts: QuizStaffAttemptView[];
  non_attempts: QuizNonAttempt[];
  pagination: QuizStaffAttemptPagination | null;
}

export interface QuizStaffAttemptListOptions {
  page?: number;
  pageSize?: number;
  state?: QuizSubmissionStateFilter;
  q?: string;
}

/**
 * Staff: quiz attempts plus active roster learners without attempts.
 * Omitting pagination options preserves the legacy full list used by the
 * grading matrix; supplying `page` asks the server for one filtered slice.
 */
export function listQuizAttempts(
  courseId: string,
  quizId: number,
  options: QuizStaffAttemptListOptions = {},
): Promise<QuizStaffAttemptListResponse> {
  const params = new URLSearchParams();
  if (options.page !== undefined) params.set("page", String(options.page));
  if (options.pageSize !== undefined) params.set("page_size", String(options.pageSize));
  if (options.state && options.state !== "all") params.set("state", options.state);
  if (options.q?.trim()) params.set("q", options.q.trim());
  const suffix = params.toString();
  return apiFetch<QuizStaffAttemptListResponse>(
    `${quizzesBase(courseId)}/${quizId}/attempts/${suffix ? `?${suffix}` : ""}`,
  );
}

/** Staff: compact release/export readiness counts for a quiz. */
export function getQuizReviewReadiness(
  courseId: string,
  quizId: number,
): Promise<QuizReviewReadiness> {
  return apiFetch<QuizReviewReadiness>(
    `${quizzesBase(courseId)}/${quizId}/review-readiness/`,
  );
}

/** Staff: save one leaf grade (score/comment/exclude) with CAS revision. */
export function saveQuizAttemptGrade(
  courseId: string,
  quizId: number,
  attemptId: number,
  questionId: number,
  body: {
    points?: string | null;
    comment?: string;
    excluded?: boolean;
    expected_revision?: number;
  },
): Promise<QuizStaffGrade> {
  return apiFetch<QuizStaffGrade>(
    `${quizzesBase(courseId)}/${quizId}/attempts/${attemptId}/grades/${questionId}/`,
    { method: "PUT", body: JSON.stringify(body) },
  );
}

/** Staff: current grade-release state for a quiz. */
export function getQuizRelease(courseId: string, quizId: number): Promise<QuizReleaseState> {
  return apiFetch<QuizReleaseState>(`${quizzesBase(courseId)}/${quizId}/release/`);
}

/** Staff: finalize grade release (idempotent, permanent-open). */
export function releaseQuiz(courseId: string, quizId: number): Promise<QuizReleaseState> {
  return apiFetch<QuizReleaseState>(`${quizzesBase(courseId)}/${quizId}/release/`, {
    method: "POST",
  });
}

// --- LMS grade export + responses CSV (P29) -------------------------------

export type QuizExportBatch = components["schemas"]["QuizExportBatch"];
export type QuizExportBatchDetail = components["schemas"]["QuizExportBatchDetail"];
export type QuizExportItem = components["schemas"]["QuizExportItem"];

export function listQuizExports(courseId: string, quizId: number): Promise<QuizExportBatch[]> {
  return apiFetch<QuizExportBatch[]>(`${quizzesBase(courseId)}/${quizId}/exports/`);
}

export function startQuizExport(courseId: string, quizId: number): Promise<QuizExportBatch> {
  return apiFetch<QuizExportBatch>(`${quizzesBase(courseId)}/${quizId}/exports/`, {
    method: "POST",
  });
}

export function getQuizExport(
  courseId: string,
  quizId: number,
  batchId: number,
): Promise<QuizExportBatchDetail> {
  return apiFetch<QuizExportBatchDetail>(
    `${quizzesBase(courseId)}/${quizId}/exports/${batchId}/`,
  );
}

export function reconcileQuizExport(
  courseId: string,
  quizId: number,
  batchId: number,
): Promise<QuizExportBatchDetail> {
  return apiFetch<QuizExportBatchDetail>(
    `${quizzesBase(courseId)}/${quizId}/exports/${batchId}/reconcile/`,
    { method: "POST" },
  );
}

export function retryQuizExport(
  courseId: string,
  quizId: number,
  batchId: number,
): Promise<QuizExportBatch> {
  return apiFetch<QuizExportBatch>(
    `${quizzesBase(courseId)}/${quizId}/exports/${batchId}/retry/`,
    { method: "POST" },
  );
}

/** Same-origin CSV download URL for the quiz's responses/scores (staff). */
export function quizResponsesCsvUrl(courseId: string, quizId: number): string {
  return `${quizzesBase(courseId)}/${quizId}/responses.csv`;
}

/** Same-origin URL for staff review of one learner's file answer. */

// --- Quiz per-question grading groups (staff) --------------------------------

/** One attempt's membership in a same-answer group for a leaf question. */
export type QuizGroupMember = components["schemas"]["QuizGroupMember"];

/** Attempts that gave the identical (canonically equal) answer. */
export type QuizAnswerGroup = Omit<
  components["schemas"]["QuizAnswerGroup"],
  "answer_feedback"
> & {
  /** Right/wrong marks for the shared answer; null for manual/file types. */
  answer_feedback: QuizStaffAnswerFeedback | null;
};

/** GET .../questions/<qid>/grading-groups/ document. */
export type QuizQuestionGradeGroups = Omit<
  components["schemas"]["QuizGradingGroupsDocument"],
  "correct_answer" | "groups"
> & {
  correct_answer: QuizCorrectAnswerDocument | null;
  groups: QuizAnswerGroup[];
};

export type QuizGroupGradeApplyBody = components["schemas"]["QuizGroupGradeApply"];
export type QuizGroupGradeApplyResult =
  components["schemas"]["QuizGroupGradeApplyResult"];
export type QuizGroupGradeResult = components["schemas"]["QuizGroupGradeResult"];

/** Staff: one leaf question's attempts grouped by identical answer. */
export function getQuizQuestionGradeGroups(
  courseId: string,
  quizId: number,
  questionId: number,
): Promise<QuizQuestionGradeGroups> {
  return apiFetch<QuizQuestionGradeGroups>(
    `${quizQuestionsBase(courseId, quizId)}/${questionId}/grading-groups/`,
  );
}

/** Staff: apply one grade (points/comment/exclude) to many attempts. */
export function applyQuizQuestionGrade(
  courseId: string,
  quizId: number,
  questionId: number,
  body: QuizGroupGradeApplyBody,
): Promise<QuizGroupGradeApplyResult> {
  return apiFetch<QuizGroupGradeApplyResult>(
    `${quizQuestionsBase(courseId, quizId)}/${questionId}/grades/apply/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}

// --- Quiz regrade requests (ADR 0085) ----------------------------------------

export interface QuizRegradeQuestionRef {
  id: number;
  title: string;
  question_type: string | null;
}

export interface QuizRegradeAttemptRef {
  id: number;
  state: string;
  submitted_at: string | null;
}

export interface QuizRegradeGradeSnapshot {
  id: number | null;
  state: string;
  points: string | null;
  max_points: string;
  source: string | null;
  comment: string;
  revision: number;
  last_grader_email: string | null;
}

export interface QuizRegradeTarget {
  attempt_id: number;
  attempt_state: string;
  grade: QuizRegradeGradeSnapshot | null;
}

type QuizRegradeRequestSchema = components["schemas"]["QuizRegradeRequest"];
type QuizRegradeRequestDetailSchema =
  components["schemas"]["QuizRegradeRequestDetail"];

export interface QuizRegradeRequestSummary
  extends Omit<QuizRegradeRequestSchema, "question" | "attempt"> {
  question: QuizRegradeQuestionRef;
  attempt: QuizRegradeAttemptRef;
}

export interface QuizRegradeRequestDetail
  extends Omit<
    QuizRegradeRequestDetailSchema,
    "question" | "attempt" | "target"
  > {
  question: QuizRegradeQuestionRef;
  attempt: QuizRegradeAttemptRef;
  target: QuizRegradeTarget;
}

export type QuizRegradeRequestResolveBody =
  components["schemas"]["QuizRegradeRequestResolve"];
export type QuizRegradeResolutionOutcome =
  QuizRegradeRequestResolveBody["outcome"];

function quizRegradeRequestsBase(courseId: string, quizId: number): string {
  return `${quizzesBase(courseId)}/${quizId}/regrade-requests`;
}

/** Staff: the quiz's regrade-request queue (pending first). */
export function listQuizRegradeRequests(
  courseId: string,
  quizId: number,
  status?: string,
): Promise<QuizRegradeRequestSummary[]> {
  const qs = status ? `?status=${encodeURIComponent(status)}` : "";
  return apiFetch<QuizRegradeRequestSummary[]>(
    `${quizRegradeRequestsBase(courseId, quizId)}/${qs}`,
  );
}

/** Staff: one request with event history and current grade context. */
export function getQuizRegradeRequest(
  courseId: string,
  quizId: number,
  requestId: number,
): Promise<QuizRegradeRequestDetail> {
  return apiFetch<QuizRegradeRequestDetail>(
    `${quizRegradeRequestsBase(courseId, quizId)}/${requestId}/`,
  );
}

/** Staff: resolve a pending request (upheld/adjusted/denied). */
export function resolveQuizRegradeRequest(
  courseId: string,
  quizId: number,
  requestId: number,
  body: QuizRegradeRequestResolveBody,
): Promise<QuizRegradeRequestDetail> {
  return apiFetch<QuizRegradeRequestDetail>(
    `${quizRegradeRequestsBase(courseId, quizId)}/${requestId}/resolve/`,
    { method: "POST", body: JSON.stringify(body) },
  );
}
