# ADR 0041: Scan-page alignment before template-region cropping

- Status: Accepted.
- Source: User-reported crop drift on scanned exam packets (regions cut
  at raw template coordinates miss student marks, especially vertical
  drift); [PLAN.md](../../PLAN.md) §3 (template-based ingestion,
  verified identity), §4 (bounded processing); [ADR 0019](0019-local-ocr-engine-and-match-evidence.md)
  (identity crops feed OCR suggestions); [ADR 0020](0020-server-side-pdf-rendering.md)
  (sandboxed render path this extends).
- Affected phases: 3 (identity crops, Verify Matches, OCR suggestions);
  11+ (answer-region benchmark crops and grading-view overlays consume
  the same aligned renders).
- Supersedes: None.
- Superseded by: None.

## Context and problem

Packet PDFs are splits of scanned batch PDFs. Scans are not perfectly
aligned to the blank template: pages translate (mostly vertically),
skew slightly, and students write/draw in the margins. Every consumer
that cuts regions at template-normalized coordinates — identity crops
for OCR and the verify UI, question-region overlays in the grading
workspace, and the answer-grouping benchmark crops — inherited that
drift, so crops could clip or miss student work.

Constraints: numpy/Pillow/pypdfium2 only (no OpenCV/scikit-image/
scipy in the environment); all raster work stays inside the ADR-0020
resource-limited render sandbox; margin ink makes naive whole-page ink
bounding boxes unreliable; low-confidence estimates must degrade to the
previous identity transform rather than risk a bad warp.

## Options considered

- **FFT cross-correlation of edge-structure masks + coarse rotation
  search (chosen)** — render scan and template pages at the same DPI,
  downsample to ≤640 px, extract gradient-magnitude edge masks (Otsu
  threshold), rotate the scan mask over ±4° in 0.4° steps, and score
  each candidate by peak FFT cross-correlation normalized as
  template-structure recall. Edge masks (not binary ink) are used so
  large uniform ink regions — heavy handwriting blobs, shaded boxes —
  contribute only boundaries and cannot blanket-cover template
  positions to fake a match. Extra student/margin structure cannot
  inflate template recall, addressing the margin-ink caveat.
- **Binary ink-mask correlation** — evaluated first; rejected after a
  synthetic scan of large filled rectangles scored perfect recall
  against unrelated template content (blob interiors cover any ink
  positions).
- **Whole-page ink bounding box / projection profiles alone** —
  rejected: margin writing directly corrupts ink extent, and profiles
  are weak for small translations on text-dense pages.
- **OpenCV feature matching (ORB/SIFT + RANSAC)** — not adopted: adds a
  heavy dependency for a problem bounded to translation + small
  rotation on same-form prints; the FFT approach is deterministic,
  ~0.3 s/page, and sufficient.
- **Scale estimation** — deliberately not implemented: packet scans are
  prints of the same form at the template's page size, so the scan
  render is uniformly resized to the template render size before
  comparison. Non-uniform scale is out of scope.

## Decision

`apps/exams/align_core.py` (sandbox-side, numpy/PIL only) estimates a
minimal transform — rotation snapped to zero below 0.4°, translation,
no scale — and `apps.exams.render_core` warps the scan render into
template pixel space inside the existing `render`/`crops` sandbox ops
via optional `align_pdf`/`align_page` parameters. The transform is
applied only when template-structure recall ≥ 0.40 and ink-density
sanity bounds hold; otherwise the scan is returned byte-identical
(status quo). Callers pass the template revision PDF for packet scans:
identity-crop extraction (`services._extract_packet_crops`), the
verify-UI crop cache (`services.packet_identity_crops`), the packet
page render endpoint (so grading overlays land correctly), the
template crop-preview endpoint, and the benchmark extraction script.
Batch-page and template-page renders are unchanged.

## Rationale

Aligning the rendered page — rather than only the crops — keeps one
coordinate space consistent across page previews, region overlays, and
crop extraction, which is what the grading workspace's
`question_regions` overlay requires. Estimate-then-warp inside the
sandbox preserves the ADR-0020 resource bounds (estimation adds ~0.3 s
and two page renders per aligned page, well inside
`EXAM_RENDER_TIMEOUT_SECONDS`). The recall-based confidence metric is
robust to the dominant noise source (student ink) by construction.

## Consequences and tradeoffs

- Real packet scans (72-packet "CornMark Test"/"Exam 1" corpus) estimate
  with confidence 0.55–0.88 and transforms of ~5–15 px translation
  (~1–2.5 mm at 150 dpi) plus occasional ≤0.8° rotation — the minimal
  fixes intended; already-aligned pages return identity.
- Crop cache keys gained an alignment pipeline pin
  (`scan-align-v1`) so pre-alignment cached crops are not served;
  `IdentityRead` rows produced before alignment remain as historical
  evidence (all 72 test-course packets are confirmed, so the
  candidate-only OCR path does not re-run them; future candidate reads
  are aligned).
- Identity reads do not record the alignment version — a future
  pipeline change would need the same cache-key treatment for OCR
  evidence if reads were ever re-used across pipeline versions.
- Alignment quality on degraded scans (heavy skew >4°, rotation >4°,
  severe blur) degrades to identity — crops stay at status quo rather
  than failing; extreme cases remain manually reviewable.
- Cost: aligned page renders/crops are ~2–4× slower (extra template
  render + ~21 FFT correlations); bounded and per-page.
- Composition with the per-revision `rotation_degrees` setting: the
  manual rotation is applied to the raw scan render *before*
  auto-alignment, so the estimator only resolves the residual skew —
  aligning first would let it absorb (then the manual rotation
  re-apply) the same ≤4° correction. `align_page` indices that fall
  outside the referenced template PDF (e.g. after a later revision
  with fewer pages) degrade to the unaligned scan rather than failing
  the render. Two further guards keep a bad estimate from producing a
  worse-than-identity warp: the global correlation peak lag must lie
  within ±20% of each page dimension (real drift is ~1%; larger peaks
  are wrap-around/periodic aliases → identity), and a non-identity
  transform must beat the zero-rotation/zero-lag recall by ≥0.02 so
  noise-level peaks on already-aligned pages cannot trigger a warp.
