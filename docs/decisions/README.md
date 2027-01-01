# Architecture Decision Records

This directory records important architectural decisions for CornMark. [PLAN.md](../../PLAN.md) remains authoritative for product requirements, phases, milestones, and intended functionality. ADRs record decision context and rationale; they do not independently change scope. [ARCHITECTURE.md](../../ARCHITECTURE.md) describes the current architecture and open questions.

## Recording a decision

- Use the next unused four-digit sequence and a descriptive kebab-case filename: `NNNN-short-decision-title.md`. Keep identifiers stable; do not renumber existing records.
- Start from [TEMPLATE.md](TEMPLATE.md). Include context/problem, options considered, decision, rationale, and consequences/tradeoffs, plus status, source, affected phases, and supersession links.
- Record significant choices about boundaries, dependencies/infrastructure, persistence, authentication/authorization, contracts, concurrency, storage, processing, or deployment. Routine local coding choices do not need an ADR.
- Write a proposed ADR before implementing a consequential unresolved choice. A proposal is not authorization to depart from PLAN.md. Use established defaults for routine choices; obtain clarification for material unresolved behavior as required by the plan.
- Use statuses Proposed, Accepted, Superseded, or Rejected. Accepted means chosen, not implemented or tested. The initial records capture confirmed decisions and actionable plan defaults; they do not assert a historical evaluation beyond the available discussion/plan.
- Do not invent alternatives considered, benchmark evidence, or decision dates. Say explicitly when only an established default is recorded. Document newly considered alternatives as new evaluation, not past history.
- Include implications for security, authorization, data integrity, tests, migration/recovery, and operations when applicable. Identify remaining questions without silently selecting answers.
- Update this index, affected documentation, and relevant tests/contracts/migrations in the implementing change. Update PLAN.md only for authorized changes to its requirements/defaults/gates.
- Preserve historical decisions. A replacement decision gets a new ADR; mark/link the old record as superseded and link the replacement back. Clarifications may be added without rewriting the original rationale as if it had always been known.

## Index

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-frontend-framework.md) | React and TypeScript frontend | Accepted (planning) |
| [0002](0002-database-selection.md) | PostgreSQL and Django ORM | Accepted (planning) |
| [0003](0003-authentication-strategy.md) | Django sessions and course-scoped authorization | Accepted (planning) |
| [0004](0004-file-storage.md) | Private persistent PDF storage | Accepted (planning) |
| [0005](0005-grading-data-model.md) | Versioned question results with optimistic concurrency | Accepted (planning) |
| [0006](0006-api-contract.md) | Same-origin REST API and generated client types | Accepted (planning); TypeScript generator selection superseded by [0012](0012-api-contract-and-types.md) |
| [0007](0007-exam-processing.md) | Template-based exam ingestion and verified identity | Accepted (planning) |
| [0008](0008-deployment.md) | Self-managed Docker Compose deployment | Accepted (planning) |
| [0009](0009-celery-rabbitmq.md) | Celery workers with RabbitMQ | Accepted (planning) |
| [0010](0010-backend-toolchain-versions.md) | Backend runtime and dependency versions | Accepted |
| [0011](0011-frontend-toolchain-versions.md) | Frontend toolchain and dependency versions | Accepted |
| [0012](0012-api-contract-and-types.md) | API contract conventions and TypeScript type generation | Accepted |
| [0013](0013-reference-deployment-and-routing.md) | Compose reference stack, Celery entry point, same-origin SPA serving | Accepted |
| [0014](0014-decimal-point-capacity.md) | Decimal point-field capacity (max_digits=8, decimal_places=2) | Accepted |
| [0015](0015-upstream-point-precision.md) | Reject upstream point values beyond two decimals | Accepted |
| [0016](0016-lms-credential-storage.md) | LMS token encryption, host validation, connection lifecycle | Accepted |
| [0017](0017-job-dispatch-and-recovery.md) | Durable job tracking and recoverable dispatch | Accepted |
| [0018](0018-pdf-validation-and-private-file-import.md) | PDF validation library, file limits, and private file import | Accepted |
| [0019](0019-local-ocr-engine-and-match-evidence.md) | Local OCR engine (RapidOCR/PP-OCRv4) and match-evidence processing | Accepted; engine selection superseded by [0037](0037-ocr-engine-rapidocr-v6.md) |
| [0020](0020-server-side-pdf-rendering.md) | Server-side PDF page rendering and identity-crop extraction (pypdfium2) | Accepted |
| [0021](0021-scan-batch-packet-splitting.md) | Scan batch splitting into fixed-size packets with provenance | Accepted |
| [0022](0022-packet-match-confirmation.md) | Packet-to-enrollment confirmation and submission creation | Accepted; packet-exclusion state/endpoint superseded by [0077](0077-remove-packet-exclusion.md) |
| [0023](0023-local-ocr-suggestions.md) | Queued local OCR pipeline and explainable roster suggestions | Accepted |
| [0024](0024-match-integrity-and-reprocessing.md) | Match-integrity audit, derived verification state, and revision-scoped OCR evidence | Accepted; `excluded` rollup count superseded by [0077](0077-remove-packet-exclusion.md) |
| [0025](0025-draft-outline-model.md) | Draft outline tree on Assignment with service-enforced invariants | Accepted |
| [0026](0026-minimal-outline-publication-guard.md) | Minimal outline publication guard ahead of P05-03 | Accepted |
| [0027](0027-leaf-rubric-configuration-model.md) | Per-leaf rubric configuration model and endpoints | Accepted |
| [0028](0028-rubric-copy-semantics.md) | Rubric copy semantics (P05-02) | Accepted |
| [0029](0029-publication-readiness-and-revisions.md) | Publication readiness and immutable configuration revisions (P05-03) | Accepted |
| [0030](0030-leaf-score-computation.md) | Leaf score computation and manual-score semantics (P06-01) | Accepted |
| [0031](0031-grading-result-saves.md) | Grading result saves — CAS, audit, and the first-save lock (P06-02) | Accepted |
| [0032](0032-active-attempt-eligibility.md) | Active-attempt eligibility, acknowledgment, exclusion, and progress (P06-03) | Accepted |
| [0033](0033-identity-correction.md) | Audited identity correction after grading begins (P06-04) | Accepted |
| [0034](0034-grading-viewer-state.md) | Per-user saved grading views and file rotation | Accepted |
| [0035](0035-export-reconciliation-and-repair.md) | Export outcome reconciliation and wrong-student repair | Accepted |
| [0036](0036-export-in-flight-race-policy.md) | Export in-flight race policy | Accepted |
| [0037](0037-ocr-engine-rapidocr-v6.md) | OCR engine upgrade to RapidOCR 3.x (PP-OCRv6) | Accepted |
| [0038](0038-student-identity-and-learner-access.md) | Student self-registration and learner access policy for code projects | Accepted (product decision; implementation not yet verified) |
| [0039](0039-code-runner-isolation.md) | Code-runner isolation technology and operational trust model | Accepted — gVisor (runsc); Phase 16 unblocked |
| [0040](0040-answer-recognizer-selection.md) | Answer-recognizer selection for answer grouping (Phase 11) | Proposed — measured on complete labels; held-out pairwise precision below provisional bar (0.915); Phase 12 comparator re-score + user threshold approval pending |
| [0041](0041-scan-page-alignment.md) | Scan-page alignment before template-region cropping | Accepted |
| [0042](0042-student-ink-enhancement.md) | Student-ink enhancement for aligned scan views | Accepted |
| [0043](0043-ink-enhancement-enclosed-fill-rescue.md) | Rescuing enclosed student ink inside the printed-exclusion band | Accepted |
| [0044](0044-prebuilt-project-environment-images.md) | Prebuilt per-version project environment images | Accepted (implemented, PR #223) |
| [0045](0045-course-join-invites-and-auto-approval.md) | Course join invites, per-course join requests, and roster-matched auto-approval | Accepted |
| [0046](0046-code-project-test-visibility.md) | Code-project test visibility — hidden/visible with per-kind reveal fields, applied pre- and post-release | Accepted |
| [0047](0047-code-project-per-case-results-and-proportional-scoring.md) | Per-case unit-test outcomes and proportional scoring for code-project tests | Accepted |
| [0048](0048-submission-bundling-and-archive-normalization.md) | Code-project submission bundling and archive normalization | Accepted |
| [0049](0049-ink-enhancement-blank-template.md) | Ink enhancement on effectively blank template pages | Accepted |
| [0050](0050-mc-option-mark-regions.md) | Multiple-choice answer grouping via option mark-regions | Accepted |
| [0051](0051-language-abstraction-for-code-projects.md) | Programming-language abstraction for code projects | Accepted |
| [0052](0052-masked-line-recognition-for-short-answers.md) | Masked ink-only crops with recognition-only OCR for short-answer grouping | Accepted |
| [0053](0053-per-language-compilation-stage.md) | Optional per-language compilation stage in the runner | Accepted |
| [0054](0054-shorter-job-item-claim-lease.md) | Shorter job-item claim lease for faster worker-loss recovery | Accepted |
| [0055](0055-superuser-managed-code-language-availability.md) | Superuser-managed code-language availability | Accepted |
| [0056](0056-stated-answer-key-for-worked-short-answers.md) | Key short-answer groups on the stated post-"=" result | Accepted |
| [0057](0057-java-as-a-second-code-project-language.md) | Java as a second code-project language | Accepted |
| [0058](0058-multi-version-exam-templates.md) | Multi-version exam templates | Accepted |
| [0059](0059-retrievable-course-join-codes.md) | Retrievable course join codes via encrypted token storage | Accepted |
| [0060](0060-cornmark-rename.md) | Product rename to CornMark | Accepted |
| [0061](0061-c-as-a-third-code-project-language.md) | C as a third code-project language | Accepted |
| [0062](0062-cpp-as-a-fourth-code-project-language.md) | C++ as a fourth code-project language | Accepted |
| [0063](0063-course-settings-with-lms-defaults.md) | Course settings with LMS defaults and instructor overrides | Accepted |
| [0064](0064-code-project-group-submissions.md) | Group submissions for code projects | Accepted |
| [0065](0065-course-anonymous-grading.md) | Course-level anonymous grading with per-enrollment identifiers | Accepted |
| [0066](0066-anonymous-grading-marked-region-redaction.md) | Black-box redaction of marked identity regions under anonymous grading | Accepted |
| [0067](0067-post-grading-rubric-amendments.md) | Score-neutral rubric amendments after grading begins | Accepted |
| [0068](0068-course-rubric-defaults.md) | Course rubric defaults for new leaf questions | Accepted |
| [0069](0069-code-project-extensions.md) | Code-project extensions for students and groups | Accepted (implemented) |
| [0070](0070-learner-exam-grade-view.md) | Learner exam grade view and course-wide grade release | Accepted (implemented) |
| [0071](0071-student-regrade-requests.md) | Student regrade requests — lifecycle, per-item targeting, resolution authority | Accepted |
| [0072](0072-post-export-regrade-reexport.md) | Targeted Canvas re-export after post-export regrade resolutions | Accepted (product decisions; implementation not started) |
| [0073](0073-direct-upload-pdf-assignments.md) | Direct-upload PDF assignments — domain model, group submissions, learner access | Accepted — implemented; verified through Phase 23 gate + Phase 24 e2e (P24-01) |
| [0074](0074-question-page-selection.md) | Per-attempt question page selection for PDF assignments | Accepted — implemented; verified through Phase 23 gate + Phase 24 e2e (P24-01) |
| [0075](0075-canvas-metadata-change-prompts.md) | Canvas-metadata change prompts for code projects | Accepted |
| [0076](0076-quizzes-domain-model-and-canvas-linkage.md) | Quizzes — domain model, Canvas linkage, and metadata sync prompts | Accepted — implemented; verified through Phase 29 gate (P29-GATE) |
| [0077](0077-remove-packet-exclusion.md) | Remove packet-level exclusion; unconfirmed candidates are ignored | Accepted (implemented) |
| [0078](0078-quiz-question-tree-and-item-semantics.md) | Quiz question tree — item semantics, expected-answer config, and edit locking | Accepted |
| [0079](0079-multiple-marker-texts-per-exam-version.md) | Multiple accepted marker texts per exam version | Accepted |
| [0080](0080-quiz-images-private-storage-and-serving.md) | Quiz images — private storage, upload validation, and serving authorization | Accepted |
| [0081](0081-quiz-attempts-autosave-and-file-answers.md) | Quiz attempts, autosave, and private file answers | Accepted |
| [0082](0082-upload-time-scan-version-detection.md) | Upload-time scan version detection with held batches | Accepted |
| [0083](0083-quiz-grading-semantics-and-release.md) | Quiz auto-grading semantics, manual overrides, and grade release | Accepted |
| [0084](0084-quiz-grading-matrix-and-answer-groups.md) | Quiz grading matrix and exact-match answer groups | Accepted |
| [0085](0085-quiz-regrade-requests.md) | Quiz regrade requests | Accepted |
| [0086](0086-quiz-option-public-id.md) | Opaque learner-facing quiz option identifiers | Accepted |
| [0087](0087-quiz-post-release-answer-keys.md) | Post-release quiz answer keys for auto-gradable items | Accepted |
| [0088](0088-javascript-as-a-fifth-code-project-language.md) | JavaScript as a fifth code-project language | Accepted |
| [0089](0089-multi-lms-provider-abstraction.md) | Multi-LMS provider abstraction — registry, normalized vocabulary, LTI direction | Accepted (abstraction implemented; additional providers and LTI unimplemented) |
| [0090](0090-typescript-as-a-sixth-code-project-language.md) | TypeScript as a sixth code-project language | Accepted |
| [0091](0091-d2l-provider-and-oauth2-credentials.md) | D2L Brightspace provider and OAuth2 credential kind | Accepted (implemented; live tenant verification pending) |
| [0092](0092-haskell-as-a-seventh-code-project-language.md) | Haskell as a seventh code-project language | Accepted |
| [0093](0093-racket-as-an-eighth-code-project-language.md) | Racket as an eighth code-project language | Accepted |
| [0094](0094-swi-prolog-as-a-ninth-code-project-language.md) | SWI-Prolog as a ninth code-project language | Accepted |
| [0095](0095-email-notifications.md) | Email notification system — event kinds, recipients, preferences, delivery | Accepted |
| [0096](0096-lti-1-3-tool-provider.md) | LTI 1.3 tool provider — launches, deep linking, NRPS roster, AGS passback | Accepted; auto-provisioning deferral amended by [0097](0097-lti-launch-course-auto-provisioning.md) |
| [0097](0097-lti-launch-course-auto-provisioning.md) | LTI launches auto-provision linked courses for instructor roles | Accepted |
| [0098](0098-pdf-assignment-draft-published-lifecycle.md) | PDF assignments get a draft/published lifecycle gating learner visibility | Accepted |
| [0099](0099-lti-assignment-sync-via-ags-lineitems.md) | LTI assignment sync via AGS lineitems | Accepted |
| [0100](0100-context-aware-lti-deep-linking.md) | Context-aware LTI deep linking and item-level launch landing | Accepted; amended by [0101](0101-cornmark-native-unlinked-assignments.md) |
| [0101](0101-cornmark-native-unlinked-assignments.md) | CornMark-native unlinked assignments and LTI assignment linking | Accepted |
| [0102](0102-provider-staff-roster-cache.md) | Provider staff roster caching and the merged roster page | Accepted |
| [0103](0103-roster-section-tracking.md) | Roster section tracking via LMS sync and LTI launch claims | Accepted |
| [0104](0104-kotlin-as-a-tenth-code-project-language.md) | Kotlin as a tenth code-project language | Accepted |
| [0105](0105-code-project-language-change.md) | Code-project language change before submissions | Accepted |
| [0106](0106-go-as-an-eleventh-code-project-language.md) | Go as an eleventh code-project language | Accepted |
| [0107](0107-swift-as-a-twelfth-code-project-language.md) | Swift as a twelfth code-project language | Accepted |
| [0108](0108-rust-as-a-thirteenth-code-project-language.md) | Rust as a thirteenth code-project language | Accepted |
| [0109](0109-disconnected-cornmark-native-courses.md) | Disconnected CornMark-native courses | Accepted |
| [0110](0110-claimed-student-id-at-course-join.md) | Claimed student ID at course join | Accepted |
| [0111](0111-quiz-file-upload-allowed-types.md) | Per-question allowed file types for quiz file uploads | Accepted |
| [0112](0112-quiz-attempt-time-limits.md) | Quiz attempt time limits and auto-submit | Accepted |
| [0113](0113-quiz-attempt-extra-time.md) | Per-attempt extra time on timed quizzes | Superseded by [0138](0138-quiz-extension-extra-time.md) |
| [0114](0114-assignment-due-date-extensions.md) | Due-date extensions for PDF assignments and quizzes | Accepted; quiz portions amended by [0138](0138-quiz-extension-extra-time.md) |
| [0115](0115-pdf-assignment-grade-release-and-regrade.md) | PDF-assignment grade release and learner regrade requests | Accepted |
| [0116](0116-regrade-request-windows.md) | Regrade-request time windows — course default with per-assessment override | Accepted |
| [0117](0117-late-submissions-and-penalties.md) | Late submissions and late-submission penalties | Accepted |
| [0118](0118-staff-submissions-on-behalf.md) | Staff submissions on behalf of learners | Accepted |
| [0119](0119-fixed-length-pdf-assignment-templates.md) | Fixed-length PDF assignment templates | Accepted |
| [0120](0120-answer-grouping-for-fixed-length-pdf-assignments.md) | Answer grouping for fixed-length PDF assignments | Accepted |
| [0121](0121-learner-answer-crops-for-fixed-length-pdfs.md) | Learner answer crops for fixed-length PDF assignments | Accepted |
| [0122](0122-grade-release-closes-learner-submissions.md) | Grade release closes learner submission intake | Accepted |
| [0123](0123-language-specific-submission-archive-ignores.md) | Language-specific submission archive ignores | Accepted (implemented) |
| [0124](0124-release-gated-learner-exam-list.md) | Release-gated learner exam list | Superseded by [0125](0125-matched-work-learner-exam-visibility.md) |
| [0125](0125-matched-work-learner-exam-visibility.md) | Matched-work learner exam visibility | Accepted |
| [0126](0126-ta-gradebook-csv-downloads.md) | TA gradebook-import CSV downloads | Accepted |
| [0127](0127-ta-answer-grouping-run-lifecycle.md) | TA answer-grouping run lifecycle control | Accepted |
| [0128](0128-ta-student-join-request-decisions.md) | TA student join-request decisions | Accepted |
| [0129](0129-ta-exam-scan-ingestion-and-matching.md) | TA exam scan ingestion and packet matching | Accepted; exam-duplication target scope partially superseded by [0135](0135-duplication-target-staff-and-instructor-sources.md) |
| [0130](0130-manual-roster-additions-and-staff-account-creation.md) | Manual roster additions and course-staff account creation | Accepted |
| [0131](0131-roster-edit-delete-and-staff-role-overrides.md) | Roster edit/delete and staff role overrides | Accepted |
| [0132](0132-ta-exam-creation-settings-and-deletion.md) | TA exam creation, regrade-window settings, and deletion | Accepted; exam-duplication target scope partially superseded by [0135](0135-duplication-target-staff-and-instructor-sources.md) |
| [0133](0133-grading-setup-editing-policy.md) | Course and assignment grading-setup editing policy | Accepted |
| [0134](0134-software-version-stamping.md) | Software version stamping (git tags, image build arg, config endpoint) | Accepted |
| [0135](0135-duplication-target-staff-and-instructor-sources.md) | Duplication target staff and instructor-only sources | Accepted |
| [0136](0136-course-staff-action-policies.md) | Course staff-action policies | Accepted |
| [0137](0137-observer-access.md) | Observer access to learner-facing workflows | Accepted; provider target semantics superseded by [0143](0143-lms-observer-explicit-targets.md) |
| [0138](0138-quiz-extension-extra-time.md) | Quiz extra time in learner extensions | Accepted |
| [0139](0139-quiz-linking-with-existing-lms-submissions.md) | Quiz linking on assignments with existing LMS submission rows | Accepted |
| [0140](0140-learner-decision-and-submission-email-outbox.md) | Durable learner decision and submission emails | Accepted |
| [0141](0141-learner-deadline-reminders-and-digest.md) | Opt-in learner deadline reminders and digests | Accepted |
| [0142](0142-portable-assessment-packages.md) | Portable assessment-package export/import | Accepted |
| [0143](0143-lms-observer-explicit-targets.md) | LMS observers require explicit student targets | Accepted |
| [0144](0144-time-limited-soft-grading-claims.md) | Time-limited soft grading claims | Accepted; matrix claimant visibility amended by [0145](0145-matrix-soft-claim-claimant-visibility.md); completion release amended by [0147](0147-completed-question-claim-release.md) |
| [0145](0145-matrix-soft-claim-claimant-visibility.md) | Matrix soft-claim claimant visibility | Accepted; completion filtering amended by [0147](0147-completed-question-claim-release.md) |
| [0146](0146-batch-scan-page-correction-and-ignored-pages.md) | Batch scan page correction and ignored pages | Accepted |
| [0147](0147-completed-question-claim-release.md) | Completed-question grading-claim release | Accepted |
| [0148](0148-job-trigger-broker-acknowledgement.md) | Acknowledge job broker triggers on receipt | Accepted |
| [0149](0149-grouping-item-parallelism.md) | Bounded intra-job parallelism for answer grouping | Accepted |

## Pending decisions

The open-decision register in [ARCHITECTURE.md](../../ARCHITECTURE.md) owns the outstanding questions, including dependency/tool selections, numeric capacity, and deployment policies. Do not create accepted ADRs for those choices until resolved. Phase evidence belongs in `docs/PROGRESS.md` once created, not in an ADR status.
