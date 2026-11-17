# ADR 0020: Server-side PDF rendering for template pages and identity crops

- Status: Accepted.
- Source: [PLAN.md](../../PLAN.md) §3 (template-based ingestion, identity
  regions), §4 (PDF processing bounds), §6 Phase 3; Issue #22 user
  decision (2026-11-16): pypdfium2 selected for raster rendering/crop
  extraction; [ADR 0018](0018-pdf-validation-and-private-file-import.md)
  for validation/subprocess-bounds precedent; [ADR 0019](0019-local-ocr-engine-and-match-evidence.md)
  for the downstream OCR consumer of crops.
- Affected phases: 3 (tasks 3A/3B/3C, gate); later phases consume the
  same render path for scan splitting/crop extraction.
- Supersedes: None.
- Superseded by: None.

## Context and problem

P03-02 requires instructors to preview a blank template's pages, mark
normalized name/ID identity regions, and preview the resulting crops
against real scans with bounded rotation/alignment. The backend must
therefore rasterize PDF pages and cut pixel regions server-side:
`react-pdf` renders in the browser for the marking UI, but crop
extraction must happen where the private PDFs already live and where
processing bounds can be enforced (PLAN.md §4, TESTING.md).

Constraints: CPU-only, offline-capable, permissively licensed,
deterministic geometry (normalized regions × recorded page dimensions),
and bounded memory/time like ADR 0018's parser sandbox.

## Options considered

- **pypdfium2 (PDFium bindings, BSD-3-Clause)** — selected by the user.
  Google's PDFium renders accurately, is actively maintained, ships
  manylinux/macOS wheels with bundled native binaries (no system
  dependency), supports `render(scale=)` → PIL image, and exposes page
  `get_size()` in points.
- **PyMuPDF (fitz, AGPL/commercial dual license)** — rejected: license
  is incompatible with an unqualified open-source default; also heavier.
- **pdf2image + poppler** — rejected: requires a system `pdftoppm`
  binary, complicating the Docker/CI images and offline guarantees.
- **pypdf-only rasterization** — rejected: pypdf does not rasterize;
  it has no renderer.

## Decision

Use `pypdfium2` for all server-side page rasterization in
`apps/exams/render.py`: `page_sizes()` (MediaBox in points, stored on
the revision), `render_page_png()` (page preview for the marking UI),
and `extract_crops()` (normalized regions → PNG crops for scan
preview and, later, the OCR pipeline). Pillow performs rotation
(around page center, bounded to ±10°) and pixel cropping.

Bounds: all PDFium/Pillow work runs in a resource-limited subprocess
(``apps/exams/render_sandbox`` → ``apps.exams.render_core``), mirroring
the ADR-0018 pattern: the parent enforces
``EXAM_RENDER_TIMEOUT_SECONDS`` wall-clock and polls the child's RSS
against ``EXAM_RENDER_MAX_MEMORY_BYTES`` (1 GiB default), while the
child applies ``RLIMIT_CPU`` plus best-effort ``RLIMIT_AS``/
``RLIMIT_DATA`` (enforced on Linux; RSS polling covers macOS). Inside
the sandbox, `MAX_RENDER_PIXELS` (4 MP) caps rendered output regardless
of MediaBox size and DPI is clamped to 36–300; page index is
bounds-checked. Requests/responses cross the boundary as base64 JSON on
stdin/stdout so no Django state or file handles are shared.

## Rationale

PDFium is the same engine Chrome/Android use, so rendering fidelity
matches what instructors see in `react-pdf`; BSD-3 avoids license
entanglement; bundled wheels keep the offline/no-system-deps guarantee.
Normalized `[x, y, w, h]` regions over recorded page dimensions make
crop geometry deterministic across DPI choices.

## Consequences and tradeoffs

- Benefits: accurate rendering, no external services, deterministic
  crop provenance, bounded output memory.
- Costs: native binary dependency (~large wheel) in backend images;
  each render op pays ~0.3 s subprocess startup — fine for preview
  endpoints; bulk scan rendering must run as Celery jobs (P03-05).
  Subprocess isolation is per-op, so a batch of crops on one page
  shares a single sandbox invocation.
- Security: rendered pages and crops are private (served only through
  authenticated same-origin routes); crop PNGs are never logged.
- Integrity: `page_dimensions` pins MediaBox geometry per revision so
  later reprocessing is reproducible.
- Tesseract remains the documented fallback OCR engine, not a
  renderer. P03-05 must route bulk crop extraction through the same
  sandbox (and Celery) rather than bypassing these bounds.
