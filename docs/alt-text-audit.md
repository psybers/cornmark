# Alternative text audit for document images and screenshots (A11Y-15)

Classification audit of every `<img>` element and image-like surface in
`frontend/src` (production `.tsx`, tests excluded), as required by ADA-plan
item A11Y-15. The plan requires each image to be classified as **decorative**,
**functional**, or **content-bearing**, and content-bearing document images to
expose the meaningful available information nearby — page number, region
labels/coordinates, recognized identity/OCR text, or an honest statement that
the content is unavailable as text — rather than generic placeholders like
"Template page 1" or "name crop".

Out of scope per the item brief: canvas-rendered PDF viewers, which already
ship text layers and the per-page extraction transcripts added in PR #590
(`components/PageTextTranscript.tsx`, `components/StaffFileTranscript.tsx`).

## Classification standard

- **Decorative** — conveys no information (logos, visual flourishes):
  empty `alt=""`, no other exposure. Correct treatment is already present
  where listed below.
- **Functional** — inside a button/link: the control carries an
  action-oriented accessible name; the image itself is ignored (`alt=""`)
  so the name is not duplicated.
- **Content-bearing** — the image itself is the content (template page
  renders, scan/crop images, UI screenshots): the alternative must convey
  the meaningful information available, or honestly state when no faithful
  text equivalent exists. Machine-recognized text, where exposed
  (verify-matches OCR detail, answer-grouping evidence), is labelled
  best-effort approximate in the UI (A11Y-01 residual) — grouping evidence
  is not a transcript. Identity-region content stays redacted under
  anonymous grading exactly as before (ADR 0066) — nothing in this audit
  exposes identity text through any new channel.

## Per-surface classification

| Surface | Location | Classification | Treatment / action |
| --- | --- | --- | --- |
| Header logo | `components/AppShell.tsx` | Decorative | `alt=""` — already correct, unchanged |
| Landing-page hero logo | `pages/HomePage.tsx` | Decorative | `alt=""` — already correct, unchanged |
| Template page render (exam) | `pages/ExamTemplatePage.tsx` | Content-bearing editing surface | **Changed**: alt is now `Template page N of M — regions: …` when the enumeration stays concise, falling back to "N regions marked; details follow in the region list" when long titles would duplicate the adjacent rows (or "no regions marked"), via `lib/imageAlt.ts` `templatePageAlt()`; full per-region numeric details (kind, question, page, x/y/width/height inputs) remain in the region list below the viewer |
| Template page render (PDF assignment) | `pages/PdfTemplatePage.tsx` | Content-bearing editing surface | **Changed**: same `templatePageAlt()` treatment |
| Identity crop previews (sample scan) | `pages/ExamTemplatePage.tsx` | Content-bearing | **Changed**: one programmatic source — the visible caption (`{kind} identity crop — sample scan page N`) labels the image via `aria-labelledby` instead of near-duplicated alt+caption. The scan page is captured when the preview runs so a later page switch cannot mislabel it |
| Option-region editor canvas | `components/OptionRegionsEditor.tsx` | Content-bearing editing surface | **Changed**: alt now states what the render is, how many option mark regions are overlaid, and that the reorderable list follows; per-option boxes have individual accessible names and keyboard nudge |
| Identity crops (verify matches) | `pages/VerifyMatchesPage.tsx` | Content-bearing | **Changed**: caption now reads `{kind} crop, page N` and labels the image via `aria-labelledby` (single programmatic source). OCR raw text remains available adjacent via the per-packet "Show OCR text" toggle, now with an explicit best-effort/never-faithful honesty line alongside engine and confidence — no new identity exposure channel added |
| Answer crops (grouping) | `pages/AnswerGroupsPage.tsx` | Content-bearing handwriting | **Changed**: alt now includes the packet page when known (`Answer crop for X on page N of the submission`); the statement at the top of the Answer groups section is precise — handwriting has no *faithful* transcription, and the machine-recognized text shown beside some crops (the grouping pipeline really does OCR them) is best-effort grouping evidence, not a reliable transcript. `EvidenceLine` itself now prefixes recognized text with "Best-effort OCR:". The full-submission zoom and the grading workspace's best-effort page transcript are the documented accommodation path |
| Blank template region thumb (grouping) | `pages/AnswerGroupsPage.tsx` | Content-bearing (near-empty blank region) | **Changed**: alt clarified to `Blank template region for {question}` |
| Batch page thumbnails | `pages/ScanBatchesPage.tsx` | Content-bearing | Already correct: alt carries batch page position and source page (`Batch page position N (source page M)`); unchanged |
| Packet page thumbnails | `components/PdfPageThumb.tsx` | Functional | `alt=""` inside a button whose aria-label is the action (`View {label} in PDF viewer`) — correct, unchanged |
| `RetryableImage` | `components/RetryableImage.tsx` | Wrapper | Passes caller alt through; callers audited above. On permanent load failure it renders a `role="img"` fallback span carrying the same alt as its accessible name with visible "unavailable" text — inventoried here as part of the image surface |
| Help article screenshots | `frontend/src/help/articles/**` + `components/HelpMarkdown.tsx` | Content-bearing illustrations | Audited all 32 screenshot placements (26 distinct image files) across the 21 articles that use them: every article is text-first — the workflow is fully described in prose/numbered steps and the screenshot is illustrative. Alt identifies the depicted page; the complete text equivalent is the adjacent article text, so each workflow is completable using the text instructions alone. No article changes needed |
| Landing-page showcase screenshots | `pages/HomePage.tsx` | Content-bearing illustrations | Alt identifies the screen; a visible caption (title + description) sits directly beneath each thumbnail — unchanged |
| Enlarged-image lightbox | `components/ScreenshotLightbox.tsx` | Content-bearing dialog | **Changed**: the enlarged image (`alt=""`, same content as the trigger thumbnail) no longer relies on the dialog label alone — the trigger image's text equivalent appears as a visible caption *in the flex flow below the image* (never overlapping it, even on small viewports) and is the dialog's description via `aria-describedby`. The dialog's own name is the concise generic "Image preview" so the equivalent is announced once, not duplicated across name and description. Decorative images (empty alt) get no caption |
| Learner answer crop (fixed-length) | `components/LearnerPdfGradesSection.tsx` | Content-bearing handwriting | `Your answer for {question}` — the learner's own handwritten answer; no text transcription of handwriting exists. Unchanged; documented here as the limitation with the submission-level transcript (where extraction applies) as the accommodation path |
| Quiz/annotation markdown images | `components/QuizQuestionEditor.tsx` (authoring), `components/AnnotationMarkdown.tsx` (rendering) | Content-bearing, author-controlled | **Changed**: quiz images can carry essential question content for learners, and insertion previously wrote the raw filename (`IMG_1234.png`) as the Markdown alt. The question editor's Insert-image flow now opens an authoring-time description prompt: a labelled "Image description (alt text)" input prefilled with the cleaned filename stem as a starting draft, visible guidance that filenames are not meaningful descriptions and essential content must be conveyed, and Insert/Cancel-insert controls; the entered text becomes the Markdown alt. Square brackets are stripped so the description cannot break the image syntax. The renderer (`AnnotationMarkdown`) passes the authored alt through unchanged, which is correct — authoring-time guidance in TESTING.md covers hand-written Markdown images |
| Enlarged screenshot trigger | `components/ScreenshotLightbox.tsx` `ZoomableImage` | Functional + content | Trigger button name is `Enlarge image: {alt}`; thumbnail img keeps the descriptive alt — correct, unchanged |

## Regression prevention

`frontend/src/alt-text-guard.test.ts` scans production sources and fails on:

- static `alt` strings (all quote/brace forms) from a blocklist of
  known-generic values ("name crop", "crop", "image", "screenshot",
  "Template page", "Question region on the blank template", …);
- the exact template-literal anti-patterns fixed here
  (`` `${c.kind} crop` ``, bare `` `Template page ${page + 1}` ``);
- the template editors dropping the shared `templatePageAlt()` helper.

The positive behavior — caption labelling, crop provenance, answer-crop
page numbers, lightbox name/description wiring, the honest-handwriting
statement, and the authoring-time image-description prompt — is covered by
rendered component assertions in the affected suites rather than brittle
source substrings.

Contributor guidance for classifying new image surfaces lives in TESTING.md's
accessibility-evidence list.

## Honest limitations

- Handwritten student work (answer crops, identity crops, scanned packets)
  has no *faithful* text equivalent. Machine recognition does exist in the
  grouping pipeline and the page-text extraction pipeline; it is exposed as
  best-effort OCR with honest labelling — grouping evidence is not a
  transcript — and where even that does not exist, the UI says so rather
  than implying the alt is a transcription.
- The option-region editor's spatial positions are keyboard-nudgeable and
  reorderable but not numeric-input editable (unlike the template region
  editors, which have full numeric rows). That is a separate spatial-editing
  gap tracked outside A11Y-15.
