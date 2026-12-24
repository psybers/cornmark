# CornMark FERPA compliance analysis and remediation plan

**Status:** Analysis completed 2026-12-24. This document identifies potential FERPA-related product, deployment, and institutional-governance gaps. It is a compliance engineering plan, not legal advice and not a determination that any current deployment violates FERPA.

This is a point-in-time source and documentation review based on `origin/main` commit `3bf07cdd` before this documentation change. It is not an exhaustive legal audit, penetration test, or review of a live deployment/database. Findings should be triaged against the institution's actual deployment configuration, contracts, course populations, and privacy-office interpretations.

## 1. Scope and interpretation

FERPA primarily obligates the educational agency or institution, not a software project in the abstract. CornMark can support a compliant deployment, but compliance also depends on the institution's annual FERPA notice, school-official/legitimate-educational-interest determinations, contracts, consent practices, directory-information policy, retention schedule, training, and incident procedures.

For this analysis, CornMark is treated as an online educational service that maintains personally identifiable information (PII) from student education records. When operated by or for an institution, the deployment and its operators must fit within the institution's FERPA framework — most commonly the school-official exception for outsourced services. That requires, among other things, institutional control over use/maintenance of the records, use only for the disclosed purpose, and no unauthorized redisclosure.

Key regulatory reference points:

- 34 CFR §99.3 — definitions of education records, PII, directory information, and biometric records.
- 34 CFR §§99.10–99.12 — inspection/review within 45 days and no destruction while an inspection request is outstanding.
- 34 CFR §§99.20–99.22 — amendment and hearing procedures.
- 34 CFR §§99.30–99.33 — consent, exceptions, disclosure records, and redisclosure limits.
- 34 CFR §99.37 — directory-information notice and opt-out rules.
- U.S. Department of Education PTAC guidance on school officials and online educational services: <https://studentprivacy.ed.gov/ferpa>.

The severity labels below are remediation priorities based on likelihood and impact of unauthorized disclosure or inability to satisfy institutional obligations. They are not legal conclusions.

## 2. Education-record data inventory

CornMark stores or transmits the following categories of student PII and education records:

| Data category | Examples in the implementation | Primary storage/transmission |
|---|---|---|
| Account and identity claims | staff/learner names, email addresses, password hashes, sessions, password-reset intent, self-asserted student names/emails/IDs | PostgreSQL, SMTP email, browser cookies |
| Roster identity | student names, provider user IDs, SIS IDs, login IDs/email addresses, enrollment state, section, staff roster rows, manual roster rows | PostgreSQL; synchronized to/from LMS providers |
| Coursework artifacts | scanned exam PDFs, direct-upload PDFs, immutable submission versions, quiz responses and uploaded files, source-code archives, execution output, page text/OCR, answer/identity crops | private-files volume plus PostgreSQL metadata |
| Assessment and feedback | rubric selections, scores, grading comments, annotations, hidden/visible test outcomes, release state, regrade requests/resolutions, review snapshots | PostgreSQL; selected totals exported to LMS |
| Provenance and audit | packet/page provenance, match history, grading-result history, annotation history, export items, join/observer events | PostgreSQL; backups |
| Delegated access | observer account identity, target enrollments or course-wide observer grants, group membership | PostgreSQL |
| Operational data | jobs/errors, notification preferences/dedupe rows, LMS tokens/connection metadata, LTI deployment data, runner debug artifacts, logs, backups | PostgreSQL, RabbitMQ, private-files, container logs, backup archives |

Handwritten scanned work and identity crops deserve conservative treatment. FERPA's definition of PII includes biometric records, and the regulatory definition explicitly lists handwriting among possible biometric-record examples. Even when CornMark's OCR is optical character recognition rather than biometric identification, the images are direct student work and may contain names, IDs, handwriting, or unrelated sensitive content.

## 3. Shared responsibility baseline

### Institution responsibilities CornMark cannot implement alone

- Determine and document which instructors, TAs, observers, operators, support staff, and contractors are school officials with legitimate educational interests.
- Include outsourced-service/school-official criteria in the annual FERPA notice.
- Execute written agreements/direct-control terms with hosting, support, SMTP, backup, monitoring, and other providers as applicable.
- Decide directory-information categories and honor student opt-outs.
- Adopt academic-records retention schedules, legal-hold rules, and destruction procedures.
- Receive, verify, and adjudicate inspection, amendment, consent, and disclosure requests.
- Train instructors/TAs and monitor actual use.

### CornMark product responsibilities

- Enforce least-privilege, course-scoped authorization and strong identity binding.
- Minimize student data exposed in APIs, emails, downloads, caches, logs, and third-party integrations.
- Preserve reliable audit evidence and support institutional disclosure records.
- Provide usable inspection/export, correction, retention/legal-hold, and deletion mechanisms.
- Fail closed in insecure production configurations.

### Deployment-operator responsibilities

- TLS everywhere, secure cookies, hardened reverse proxy, restricted database/broker access, secrets management, encrypted backups/storage, restoration drills, log protection, and incident response.
- Keep live and demo data strictly separated; never use production student data in tests, screenshots, fixtures, docs, or demo seeds.

## 4. Findings and suggested fixes

### FERPA-01 — Provider-backed observers receive course-wide access to every active student

**Severity: Critical**

**Evidence:** ADR 0137 deliberately broadens provider observer semantics: a provider-reported observer receives `observe_all=true`, dynamically covering every active learner in the course, including later additions (`docs/decisions/0137-observer-access.md`; `backend/apps/courses/services.py`). Manual observer grants do target explicit enrollments, but neither manual nor provider grants record a FERPA legal basis, consent artifact, or verified relationship to the observed student.

**Why this is a risk:** Parents, guardians, advisors, or other observers are not automatically school officials with legitimate educational interest in every student's education records. Course-wide disclosure is far broader than a linked-observer relationship and is difficult to justify as necessary for the observer's role. Automatically creating a passwordless account and queueing reset delivery also means access depends heavily on the accuracy and verification of the provider-reported email/login ID.

**Suggested fix:**

1. Replace provider `observe_all` behavior with explicit observee links imported from the LMS where available, or require instructor selection/confirmation before any access.
2. Add required authorization metadata to every observer grant: relationship type, legal basis (consent, school official, other exception), approving authority, evidence/reference, expiration/review date, and institution-entered notes.
3. Require activation confirmation before provider-created observer accounts become usable; do not treat a syntactically valid email as proof of control.
4. Add an institution-level kill switch/default for observer access, with course-wide observer access disabled unless explicitly approved by policy.
5. Audit each observer data view/download with actor, target enrollment, timestamp, endpoint/data category, and legal basis snapshot.
6. Until corrected, document the behavior prominently as a production blocker and recommend disabling or not syncing observer roles.

### FERPA-02 — Learner identity proofing is self-asserted, and auto-approval can bind an account to the wrong roster identity

**Severity: Critical**

**Evidence:** PLAN.md explicitly permits student self-registration without email verification. ADR 0045/0110 allows auto-approval when a claimed email or claimed student ID exactly matches one active roster `login_id`/SIS ID in the invited course. ADR 0045 itself acknowledges that anyone who knows a classmate's institutional login/SIS ID could claim it and be auto-linked.

**Why this is a risk:** A course invite code plus knowledge of a student's email or student ID is not strong evidence that the registrant is that student. A false binding can disclose submissions, grades, feedback, group membership, and coursework to an impostor and can allow submissions or regrade requests in the victim's name. Manual approval reduces but does not eliminate risk because staff are still comparing self-asserted values.

**Suggested fix:**

1. Prefer institution-controlled identity proofing: LTI launch binding to a platform `sub`/user ID, campus SSO, or another verified identity claim; store the durable binding rather than matching only email text.
2. At minimum, verify control of the claimed institutional email before any approval or auto-approval.
3. Disable roster-match auto-approval by default; make it an institution-level opt-in with a written risk acceptance.
4. Require staff approval UX to show exact/mismatched roster evidence, prior conflicting claims, duplicate accounts, and an explicit identity-verification attestation before linking.
5. Add post-binding anomaly detection and rapid unlink/revocation: repeated failed claims, cross-course reuse anomalies, student ID collisions, and account/email changes.
6. Periodically revalidate access when roster enrollment becomes inactive or provider identity changes.

### FERPA-03 — Students can add other students to groups without that student's consent, exposing roster/work/result information

**Severity: High**

**Evidence:** ADR 0064 and the group APIs allow any current member to add any active roster student, including someone without a login account, and to remove other members. Learner endpoints expose a candidate list of roster names. Current group members can see group attempts, and PDF assignments mirror the same model (`backend/apps/projects/groups_api.py`, `backend/apps/pdfassignments/groups_api.py`).

**Why this is a risk:** Students are not ordinarily school officials with legitimate educational interest in one another's education records merely because they are classmates. Adding a non-consenting student can disclose their enrollment and association with the work, affect their grade record, and expose shared attempt history/feedback. Exposing a class-wide candidate list also increases unnecessary disclosure of names/enrollment status.

**Suggested fix:**

1. Change group formation to invitation/acceptance: staff or a member may invite; the added student must accept before membership becomes active. Staff corrections remain possible but should be audited.
2. Provide a clear pre-formation notice describing exactly which artifacts, attempts, comments, scores, and membership data groupmates can see.
3. Minimize candidate discovery: use exact institutional email/ID lookup or institution-approved class roster visibility rather than exposing the full roster by default.
4. Separate shared group artifacts from individual artifacts. Do not expose a member's pre-join or post-leave individual attempts/comments to groupmates unless that disclosure is necessary and disclosed.
5. Consider institutional policy configuration for whether learner-created groups are allowed at all.

### FERPA-04 — There is no complete inspection-and-review workflow for education records

**Severity: High**

**Evidence:** The learner UI intentionally gates feedback by course-wide release and exposes only selected learner-facing workflows. There is no institution/administrator workflow that gathers all records CornMark maintains for one student across scans, uploaded PDFs, quiz attempts/responses, source submissions, execution output, grading history/comments, annotations, group membership, join/observer records, regrade events, export history, and audit metadata.

**Why this is a risk:** FERPA inspection rights are not limited to information an instructor has chosen to release in the ordinary UI. Institutions must provide an opportunity to inspect and review education records within 45 days, subject to statutory limitations and protection of other students' records. Release-gated learner screens are useful but are not a substitute for a records-response process.

**Suggested fix:**

1. Build an authorized records-request workflow for the institution's records custodian: verify requester identity, select student/scope, track receipt/due dates, generate a review package, record completion, and preserve evidence.
2. Produce a structured export inventory covering every data category in §2, with human-readable files plus machine-readable metadata and explanations needed to interpret them.
3. Redact or segregate information about other students in group work and multi-student artifacts. Do not over-release whole-class rosters or other students' contributions.
4. Include scan provenance, audit histories, grading comments/annotations, regrade events, observer grants, and export/disclosure history where they are education records.
5. Add an outstanding-request legal hold that blocks deletion/destruction until the request is fulfilled.
6. Document the division of responsibility: CornMark generates the complete application record set; the institution decides what must be produced and performs legal review/redaction.

### FERPA-05 — Regrade requests do not cover FERPA amendment/correction rights

**Severity: High**

**Evidence:** CornMark has regrade/dispute workflows and instructor-controlled identity corrections, but no distinct student records-amendment workflow that records the alleged inaccuracy, institutional decision, hearing process, outcome, or statement of disagreement.

**Why this is a risk:** FERPA amendment rights are not ordinary grade appeals, and substantive academic judgments generally remain governed by institutional academic processes. However, incorrect identity attribution, roster data, submission ownership, timestamps, comments, group membership, or procedural metadata can be factual record inaccuracies. Treating every issue as only a regrade request leaves no compliant path or evidence trail.

**Suggested fix:**

1. Add a separate records-correction request type with categories for identity attribution, roster identity, submission ownership, timestamps, group membership, comments/metadata, and other factual inaccuracies.
2. Route requests to the institution-designated records custodian or instructor according to policy; record decision, rationale, correction/no-correction action, hearing status, and final outcome.
3. Link factual corrections to the existing audited domain correction flows; never use generic admin edits to rewrite history.
4. If the institution declines amendment, capture the required hearing path and any student statement of disagreement according to institutional procedure.
5. Keep academic regrade disputes separate but cross-reference them when both processes apply.

### FERPA-06 — Retention, deletion, legal hold, and backup expiry are incomplete

**Severity: High**

**Evidence:** `docs/operations.md` states that grading results/audit are append-only and never deleted by the app, private files have no automatic deletion, academic-record retention periods remain the institution's decision, and no deletion procedure exists beyond demo reset. Backup/off-host retention is likewise left to deployment practice.

**Why this is a risk:** FERPA does not impose one universal retention period, but institutions must be able to execute their own schedules, contracts, destruction commitments, and legal holds. Indefinite retention expands breach impact and makes it impossible to honor destruction obligations. CornMark also must not destroy records subject to an outstanding inspection request.

**Suggested fix:**

1. Add a data-class retention model covering roster rows, registration claims, observer grants, submissions/files/crops/OCR, grading/audit history, regrade records, operational jobs, notification rows, logs, runner artifacts, and backups.
2. Implement institution-configurable retention schedules and course close/archival states. Retention defaults should be conservative but executable.
3. Implement approved deletion/anonymization workflows that cascade consistently through PostgreSQL rows, private-file objects, runner artifacts, and job/error references while preserving required non-student operational integrity evidence.
4. Add legal holds for inspection requests, amendment proceedings, litigation, audits, and investigations; holds must override automated deletion.
5. Define backup retention/expiry and test deletion propagation. If immediate backup deletion is impractical, use encrypted backups with documented expiration and restore-time suppression of expired records.
6. Produce a certificate/audit record of what was deleted, when, by whom, under which authority, and what remains under hold.

### FERPA-07 — Disclosure and access evidence is fragmented and lacks legal-basis/consent recording

**Severity: High**

**Evidence:** The application has strong mutation/history records for grading, join decisions, observer grant lifecycle, release, and LMS export. It does not have a unified disclosure ledger recording recipient, data categories, purpose, legal basis, consent reference, redisclosure notice, or external request details. Bulk CSV downloads are not separately audited as disclosure events.

**Why this is a risk:** 34 CFR §99.32 requires institutions to maintain records of covered requests/disclosures, including parties and legitimate interests, subject to exceptions. Internal school-official access, access by the eligible student, directory-information requests, and some consented disclosures have exceptions, but the system currently cannot reliably show which exception or basis applied. Observer access and exported CSVs can become uncontrolled copies outside the application.

**Suggested fix:**

1. Add a central `EducationRecordDisclosure` ledger: student/scope, recipient, recipient type, data categories, purpose, legal basis/exception, consent artifact/reference, requester verification, actor, timestamp, expiration, and redisclosure notice.
2. Record observer activation/grant use, external records responses, non-routine staff disclosures, and manual export/download events. Do not attempt to log every ordinary UI read if the institution determines it is exempt internal school-official use; focus on consequential/bulk/external disclosures.
3. Audit bulk CSV downloads and gradebook/response exports with actor, assignment/data scope, row count, hash, filename, and policy state.
4. Surface the ledger to authorized records custodians and include it in the student's inspection package as required.
5. Make consent artifacts references, not uploaded unrestricted copies visible to ordinary staff; protect them as sensitive records.

### FERPA-08 — Student-derived artifacts are browser-cacheable for long periods, and some responses lack explicit cache controls

**Severity: High**

**Evidence:** Exam batch/packet PNG rendering uses `Cache-Control: private, max-age=31536000, immutable` (`backend/apps/exams/api.py`). Answer crops use the same one-year directive (`backend/apps/grouping/api.py`). The packet PDF endpoint sets no explicit `Cache-Control` at all. Many authenticated JSON endpoints also lack a global no-store policy. Other newer file endpoints correctly use `private, no-store`, showing inconsistent behavior.

**Why this is a risk:** `private` permits persistent storage in the user's browser cache. On shared, lost, or unmanaged devices, scans, handwriting, answer images, and PDF bytes can remain recoverable after logout or after course access is revoked. Missing headers invite heuristic caching. This is a concrete unauthorized-disclosure hardening issue even when server-side authorization is correct.

**Suggested fix:**

1. Use `Cache-Control: private, no-store` (plus `Pragma: no-cache` where appropriate) on every authenticated API response and every student-derived file/image/JSON response unless a documented exception contains no student data.
2. Keep server-side render caches for performance; browser caching is the disclosure boundary.
3. Add a global middleware/default for authenticated API responses and endpoint regression tests that enumerate every file/crop/PDF/transcript route.
4. Reassess instructor-authored template/quiz images separately, but do not use their lower sensitivity to justify caching student artifacts.
5. Document shared-device guidance and provide logout/session-expiry behavior, while recognizing logout cannot remove already cached bytes.

### FERPA-09 — Email can disclose education-record content over weakly controlled transport and storage

**Severity: Medium-high**

**Evidence:** Production defaults use SMTP, but `DJANGO_EMAIL_USE_TLS` defaults false. Regrade-resolution email includes the instructor note verbatim. Staff join-request email includes claimed student name/email. Automatically provisioned staff/observer accounts receive password-reset links whose possession can activate access.

**Why this is a risk:** Email passes through SMTP relays, mailboxes, backups, mobile devices, and forwarding chains outside CornMark's authorization boundary. Sending free-text feedback or access-creating links multiplies disclosure and account-takeover risk. TLS between CornMark and the first relay does not guarantee end-to-end encryption, so content minimization is essential.

**Suggested fix:**

1. Require TLS-authenticated SMTP in the production configuration profile and document that mailbox-provider access must be covered by institutional policy/contract.
2. Remove instructor notes, grades, detailed feedback, and unnecessary student identifiers from email. Send "a request was updated; sign in" notifications with a link instead.
3. Keep password-reset links single-use/short-lived, but delay observer activation until the grant's legal basis and target relationship are verified.
4. Consider institution-only notification domains and per-kind content templates reviewed by the institution.
5. Record notification content classes in the data inventory and include email systems in processor/direct-control review.

### FERPA-10 — Production transport/storage protection remains heavily operator-dependent

**Severity: Medium-high**

**Evidence:** The reference Compose stack explicitly disables secure cookies and SSL redirect for plain HTTP localhost. Production TLS is documented as a manual reverse-proxy task, and the production readiness checklist still has unchecked items for TLS, off-host encrypted backup destination, restore drills, and live deployment verification. Database/private-files volumes are not application-encrypted; backups are only required to be encrypted by operator policy.

**Why this is a risk:** FERPA does not prescribe a specific encryption algorithm, but PTAC guidance expects reasonable security methods. A deployment copied from the reference stack or operated without disk/backup encryption exposes education records in transit or at rest. Because readiness items are manual, the product can be running with sensitive data before controls are proven.

**Suggested fix:**

1. Provide a distinct production Compose/override profile that fails startup when TLS/proxy/cookie settings are inconsistent rather than silently accepting insecure settings.
2. Make `check --deploy`, backup-destination verification, encryption evidence, and restore drill completion part of a pre-production gate recorded outside source control.
3. Use encrypted host volumes/object storage/KMS where available; document threat model and key custody. Consider application-level encryption for the most sensitive artifacts if volume encryption cannot be guaranteed.
4. Restrict database, RabbitMQ, Docker socket, backup, and shell access to named operators; use MFA/bastion controls outside the app and log administrative access.
5. Add periodic configuration drift checks that alert if secure settings are disabled after startup.

### FERPA-11 — Default staff delegation and bulk exports may exceed institutional least-privilege determinations

**Severity: Medium**

**Evidence:** Course policy defaults allow all staff (including TAs) to release grades, export grades to the LMS, and update the learner roster; extensions default instructor-only. Review and gradebook CSV downloads are member-readable. The gradebook CSV intentionally includes real names and synced LMS identifiers.

**Why this is a risk:** FERPA does not define a universal instructor/TA permission matrix; institutions must decide which school officials have legitimate educational interests. Broad defaults can silently authorize every TA across high-impact actions and bulk portable exports before the institution makes that determination. Downloaded CSVs are easy to redisclose or retain outside managed storage.

**Suggested fix:**

1. Prefer `instructors_only` defaults for high-impact actions in new courses, or require explicit acknowledgment during course setup before `all_staff` becomes effective.
2. Add separate policy controls for bulk CSV download, roster visibility of SIS/login IDs, and observer management rather than inferring all read access from course membership.
3. Audit downloads per FERPA-07 and display a handling warning/export notice.
4. Watermark or metadata-tag locally generated CSVs where feasible and document secure-storage/destruction expectations.
5. Provide a deployment-level policy template institutions can align to their legitimate-educational-interest determinations.

### FERPA-12 — Processor/subprocessor and integration governance is not yet a compliance artifact

**Severity: Medium-high**

**Evidence:** CornMark integrates with LMS platforms through REST/OAuth/LTI, sends SMTP email, stores backups/files on operator infrastructure, and may use external package indexes for runner dependencies. The LTI registration document uses Canvas `privacy_level: public`. OCR is local, which is positive, but there is no single deployment artifact listing data recipients, purposes, data categories, hosting locations, security controls, contract status, and deletion/return obligations.

**Why this is a risk:** Under the school-official exception, outsourced providers must be under the institution's direct control regarding use/maintenance of education records, use PII only for the disclosed purpose, and comply with redisclosure limits. Missing contracts/inventory makes the institution unable to demonstrate why disclosures were permitted.

**Suggested fix:**

1. Maintain a deployment-specific data-flow/processor inventory covering hosting operator, server administrators, SMTP/mailbox provider, LMS providers, backup storage, log/monitoring services, package indexes, and any future external OCR/AI services.
2. For each recipient record purpose, data categories, necessity, contract/legal basis, direct-control mechanism, redisclosure restriction, retention/deletion terms, breach-contact path, and subprocessors.
3. Reduce LTI/platform data sharing to the minimum viable claims/scopes and document why `privacy_level: public` is required if retained.
4. Do not enable external OCR/AI/analytics/error telemetry with student content by default; require an explicit privacy ADR and institutional approval.
5. Provide a vendor/deployment questionnaire or DPA checklist institutions can incorporate into procurement.

### FERPA-13 — Directory-information status and confidentiality opt-outs are not modeled

**Severity: Medium**

**Evidence:** Roster sync stores names, login IDs, SIS IDs, sections, and enrollment state, but no confidentiality/directory-opt-out indicator. Learner group candidate surfaces can expose classmate names; observer and operational workflows do not evaluate directory-information status.

**Why this is a risk:** Institutions may designate some information as directory information, but students can opt out, and non-directory identifiers cannot be used to confirm or disclose directory information. CornMark should not make its own assumption that names, enrollment status, or identifiers are public merely because they appear in an LMS roster.

**Suggested fix:**

1. Import or manually record institution-supplied confidentiality/directory-opt-out state where the LMS supports it.
2. Suppress or minimize roster exposure in learner-facing grouping/discovery surfaces when not necessary for the class function; never expose SIS/login IDs to classmates.
3. Do not treat directory-information status as authorization for observer access, bulk exports, or non-class disclosures.
4. Document the limited statutory rule that directory opt-out does not prevent requiring name/identifier use in a class in which the student is enrolled, and leave implementation details to institutional policy.

### FERPA-14 — Security monitoring, incident response, and administrative-access accountability are not defined end-to-end

**Severity: Medium**

**Evidence:** Operations documentation covers runner incident recovery, backups, and service recovery, but there is no student-privacy incident-response runbook, breach escalation matrix, evidence-preservation procedure, or centralized administrative/security audit review process. Django superusers and infrastructure operators necessarily have broad access to the database/files.

**Why this is a risk:** FERPA itself does not prescribe a breach-notification rule, but unauthorized disclosure undermines the consent/exception framework, and state law/contracts often impose breach duties. Without access monitoring and response ownership, institutions cannot detect or investigate inappropriate access by insiders, compromised accounts, or exposed caches/backups.

**Suggested fix:**

1. Write a privacy incident runbook: triage, containment, evidence preservation, student-data scope assessment, institutional privacy officer notification, contractually required notices, remediation, and post-incident review.
2. Centralize authentication failures, privilege/membership changes, observer grants, export/download events, administrative actions, and unusual bulk reads in protected logs with retention and restricted access.
3. Add alerts for impossible travel/velocity where feasible, repeated join-claim abuse, bulk export bursts, mass file reads, and permission changes.
4. Use named operator accounts, MFA-controlled infrastructure access, least-privilege database roles, and documented break-glass procedures; avoid shared superuser credentials.
5. Test incident procedures with tabletop exercises before production use.

## 5. Prioritized remediation roadmap

### Phase A — Immediate disclosure-risk reduction

1. Fix cache behavior for all student artifacts and authenticated APIs (FERPA-08). This is a small, concrete code change and should land first.
2. Operationally disable or avoid provider observer synchronization/course-wide observer use until observee linking and authorization metadata exist (FERPA-01).
3. Disable roster-match auto-approval in production configuration unless the institution explicitly accepts the risk; require stronger identity proofing design (FERPA-02).
4. Require TLS SMTP where feasible and remove free-text education-record content from email bodies (FERPA-09).
5. Add deployment warnings/blockers for plaintext HTTP, missing backup encryption, and missing observer/auto-join risk acceptance (FERPA-10).

### Phase B — Authorization and consent model corrections

1. Implement explicit observer-target mapping, legal-basis metadata, activation confirmation, and disclosure audit (FERPA-01/07).
2. Implement verified identity binding through LTI/SSO or verified email and redesign manual approval evidence (FERPA-02).
3. Replace unconditional group addition with invitations/acceptance and minimize roster/groupmate exposure (FERPA-03).
4. Revisit TA/default policy granularity and add bulk-download audit/policy controls (FERPA-11/13).

### Phase C — Student-records rights workflows

1. Build the inspection/review request and export workflow, including legal hold (FERPA-04).
2. Build the factual records-amendment/correction workflow and connect it to audited domain corrections (FERPA-05).
3. Build the central disclosure ledger and custodian reporting interface (FERPA-07).

### Phase D — Lifecycle and institutional operations

1. Implement configurable retention, deletion/anonymization, legal hold, backup expiry, and deletion verification (FERPA-06).
2. Produce the processor inventory, contract checklist, incident-response runbook, security monitoring, and production readiness evidence (FERPA-10/12/14).
3. Complete an institutional tabletop review using a synthetic multi-student dataset before any production pilot.

## 6. Acceptance criteria for a FERPA-ready deployment

A deployment should not be described as FERPA-ready merely because authentication and course authorization work. Minimum evidence should include:

- Institutional approval records identifying who may access each data category and why.
- Observer access limited to verified/authorized observees, with legal-basis metadata and no unintended course-wide default.
- Student accounts bound to verified institution-controlled identities; no unverified email/student-ID auto-linking.
- Group membership requires acceptance or documented institutional authorization.
- A records custodian can satisfy a synthetic student's inspection request within the institutional deadline using only documented procedures.
- A factual correction request can be adjudicated without direct database manipulation and with complete audit evidence.
- Retention/legal-hold/deletion procedures execute across database, files, runner artifacts, logs, and backups according to the institution's schedule.
- Covered disclosures, bulk exports, and observer access are reconstructable from durable audit/disclosure records.
- No student-derived response is persistently browser-cacheable; no client-facing production traffic is plaintext, and any plaintext hop after TLS termination is confined to the documented trusted deployment network; backups/storage are encrypted and restore-tested.
- SMTP/hosting/backup/LMS/logging providers are inventoried with contract/direct-control review complete.
- A privacy incident tabletop exercise has been completed and gaps remediated.
- No real student identifiers appear in fixtures, screenshots, tests, documentation, commits, or demo data.

## 7. Open institutional decisions

Before implementation details are finalized, the deploying institution should answer:

1. Is the deployment postsecondary-only, K-12, or mixed? Who holds FERPA rights in each population?
2. Are observers school officials, consented delegates, parents exercising rights, or another category? What evidence is required?
3. Which TA duties are legitimate educational interests in each course/department?
4. What is the approved academic-records retention schedule for submissions, scans, feedback, audit rows, operational logs, and backups?
5. What directory-information designations and confidentiality flags exist in the LMS/SIS, and can they be synchronized?
6. Which email, hosting, backup, monitoring, and support providers are approved, and what contract terms are required?
7. What verification is acceptable for student identity when LTI/SSO binding is unavailable?
8. What records custodian owns inspection/amendment decisions, redaction, and production of the final response?
9. What incident notification timelines and contacts are required by institutional policy, contracts, and state law?

## 8. Positive controls already present

The repository already contains meaningful privacy/security controls that should be preserved:

- Course-scoped server authorization with hidden-course behavior for unauthorized users.
- Private file storage outside the public web root with opaque keys, path validation, and authenticated delivery.
- Encrypted LMS tokens and invite codes using managed keys.
- Local OCR processing rather than external OCR by default.
- Append-only grading/matching history and explicit release/export controls.
- CSRF, secure-cookie defaults outside debug, throttling, password validation, and uniform anti-enumeration responses in several flows.
- Roster/manual-row provenance, immutable submission versions, and provider resync protections.
- Documentation that already identifies backups, TLS, live verification, and retention ownership as production blockers.

These controls are necessary but not sufficient for FERPA readiness. The highest-risk gaps are the authorization/legal-basis models for observers and learners, student-to-student group exposure, missing rights/lifecycle workflows, and browser/email/third-party disclosure boundaries.
