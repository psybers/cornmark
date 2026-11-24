# ADR 0037: OCR engine upgrade to RapidOCR 3.x (PP-OCRv6)

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (identity matching rules), §4, §6 Phase 3; [ADR 0019](0019-local-ocr-engine-and-match-evidence.md) follow-up evaluation; local evaluation run 2026-11-23 (evidence below).
- Affected phases: 3 (tasks 3B/3C, gate evidence).
- Supersedes: [ADR 0019](0019-local-ocr-engine-and-match-evidence.md) engine selection only — its alignment, normalization, and confidence decisions stand.
- Superseded by: None.

## Context and problem

ADR 0019 selected `rapidocr_onnxruntime` 1.4.4 (PP-OCRv4 models) after a
24-crop synthetic evaluation, and its 2026-11-17 follow-up on 72 real
scans recorded only **26/72 (36%) exact institutional-ID matches**
(0.826 mean digit accuracy). With the suggestion-only design, roughly
two thirds of real packets fell back to manual matching — usable but
weaker than the engine should deliver.

Investigation showed the bottleneck was not the roster matcher but the
engine's detection stage: PP-OCRv4-era detection cropped the identity
regions poorly on real scans, so even a correct matcher could not
recover the ID. RapidOCR 3.x ships a rewritten pipeline with PP-OCRv6
detection/recognition ONNX models and a typed `RapidOCROutput` API.

## Options considered

- **Stay on `rapidocr_onnxruntime` 1.4.4 (PP-OCRv4)** — rejected: the
  measured 36% exact-ID rate on real scans is the floor this decision
  exists to raise; the package is also unmaintained relative to the
  upstream `rapidocr` project.
- **`rapidocr` 3.10.0 (PP-OCRv6 det/rec small ONNX models,
  onnxruntime CPU)** — evaluated on the same 72-scan corpus and
  selected.
- **EasyOCR / PaddleOCR / other engines** — not re-evaluated; ADR 0019
  already found no evidence they beat the RapidOCR family on this
  task, and PP-OCRv6 closed the measured gap.
- **External OCR services** — still rejected by PLAN.md (student
  images never leave the server).

## Evaluation evidence (run 2026-11-23, macOS arm64)

Method: identical to the ADR 0019 follow-up — the same 72 real scanned
exam pages, page-1 identity-row crops at 3x render (hand-tuned
`ID_BOX`/`NAME_BOX`), onnxruntime CPU inference. `rapidocr` 3.10.0 run
in a scratch venv; per-crop calls go through the same
`apps.exams.ocr_core._get_engine()` entry point the sandbox uses.
Private fixtures and per-page outputs are not committed; aggregate
results only.

| Engine | Exact 8-digit ID | Mean digit accuracy | Mean name char-accuracy |
|---|---|---|---|
| RapidOCR PP-OCRv4 (`rapidocr_onnxruntime` 1.4.4) | 26/72 (36%) | 0.826 | 0.655 |
| RapidOCR PP-OCRv6 (`rapidocr` 3.10.0) | **63/72 (87.5%)** | **0.975** | **0.772** |

The remaining 9 ID misses are genuine recognition errors on degraded
cursive/print, not detection failures — they correctly stay
unresolved/ambiguous under the matching rules. Name accuracy improved
but cursive names remain weakly recognized, consistent with name
evidence staying supporting-only. `OCR_CONFIDENCE_FLOOR = 0.5` is
carried over unchanged; v6 score distributions were not separately
calibrated, and per ADR 0019 confidence never gates confirmation.

## Decision

Select **`rapidocr` 3.x (PP-OCRv6 ONNX models, onnxruntime CPU backend)
as the local OCR engine**, replacing `rapidocr_onnxruntime`. Concretely:

- `pyproject.toml` pins `rapidocr>=3.10.0,<4` plus an explicit
  `onnxruntime>=1.32,<2` — rapidocr 3.x treats inference backends as
  optional auto-detected extras and does not declare onnxruntime.
- `apps.exams.ocr_core` imports `RapidOCR` from `rapidocr`, reads
  `RapidOCROutput.txts`/`.scores` (the 1.x `(result, elapse)` tuple API
  is gone), and reports engine `"rapidocr"` with the package version on
  every `IdentityRead`.
- Models are bundled in the wheel (~31 MB vs ~17 MB) — still no runtime
  downloads, preserving the offline requirement. `opencv-python` is
  replaced by `opencv-python-headless`, so the X11/GL apt packages are
  dropped from the backend image.
- Reads record `engine="rapidocr"`; `_packets_needing_ocr` treats reads
  produced under a different engine name as stale (same rule as a
  superseded template revision), so candidate packets re-OCR on the
  next enqueue after upgrade. Confirmed/excluded packets are
  unaffected — their matches were instructor-verified.

## Rationale

The measured exact-ID rate nearly triples (36% → 87.5%) on the same
fixtures with the same matching rules, directly reducing manual
matching load — the Phase 3 gate's intent. The change stays inside the
existing typed-adapter boundary (`ocr_core`/`ocr_sandbox`), keeps all
PLAN.md invariants (local-only inference, suggestion-only matches,
provenance per read), and costs one dependency swap plus a small API
adaptation. PP-OCRv6 models remain Apache-2.0 licensed.

## Consequences and tradeoffs

- The sandbox contract (`recognize` → `{text, confidence, lines}` per
  crop) is unchanged; deterministic tests stub `ocr.recognize_crops`
  and are unaffected. The real-engine smoke test
  (`test_real_rapidocr_recognizes_printed_text`) exercises the new
  path.
- `engine_version()` now reports the `rapidocr` package version;
  historical `IdentityRead` rows keep `rapidocr_onnxruntime` + 1.4.4
  provenance.
- Old-engine candidate packets become OCR-pending after deploy and are
  re-read on the next `enqueue_ocr` (split or the exam-ocr endpoint);
  their reads and suggestions are replaced atomically per packet.
- Model working set grows ~14 MB; the 1.5 GiB RSS bound and 120 s
  timeout are unchanged and remain conservative for crop sets.
- Handwriting accuracy is still not guaranteed — the 9 remaining ID
  misses and weak cursive names reinforce that verification stays
  manual (ADR 0023 rules unchanged).
- Dependency note: `rapidocr` resolves `opencv-python-headless`,
  `numpy<3`, `pyclipper`, `Shapely`, `omegaconf`, `requests`,
  `colorlog`, `tqdm`, `six`, `PyYAML` — all CPU wheels already in the
  lockfile's ecosystem; the backend image sheds the X11/GL apt layer.
