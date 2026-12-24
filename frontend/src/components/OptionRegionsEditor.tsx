import { useCallback, useEffect, useId, useRef, useState } from "react";

/** One option mark-region: normalized ``[x, y, w, h]`` inside the region image. */
export interface OptionRegion {
  rect: number[];
  [key: string]: unknown;
}

type DragState =
  | { kind: "move" | "resize"; index: number; startX: number; startY: number; orig: number[] }
  | { kind: "create"; startX: number; startY: number };
import { InlineError } from "./states";
import { Button } from "./Button";
import { CoordinateInput, validateRegionRect, type Rect } from "./templateRegionEditor";
import {
  FULL_GLYPH_PX,
  hitSlopVars,
  planOverlayRemove,
  planRegionHandles,
  useRenderedSize,
} from "../lib/regionHandles";
import {
  PoliteLiveRegion,
  REGION_KEYBOARD_INSTRUCTIONS,
  arrowKeyDelta,
  describeRect,
  nudgeRect,
  ordinal,
  resizeRectSE,
  usePoliteAnnouncer,
} from "../lib/regionKeyboard";

const MIN_SIZE = 0.01;

function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v));
}

function moveRegion(regions: OptionRegion[], index: number, delta: number): OptionRegion[] {
  const target = index + delta;
  if (target < 0 || target >= regions.length) return regions;
  const next = [...regions];
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}

/** One rendered option-region box. Measures its own rendered CSS-pixel
 * size so the resize handle adapts (lib/regionHandles.ts): the visual
 * glyph shrinks for very small regions and the hit-slop shrinks only
 * where the full 24px would overlap neighboring affordances — small
 * regions at zoomed-out scales cannot meet WCAG 2.5.8 spacing, with the
 * keyboard editing contract and the numeric inputs as the documented
 * equivalent alternatives. Normal-sized regions render exactly as before.
 * The overlay remove × renders only when the region is large enough for
 * it to sit *inside* the region's own top-left corner without its hit
 * area crossing the region edges or meeting the resize handle's slop
 * (planOverlayRemove); smaller regions are deletable through the
 * full-size remove buttons in the region-order list below the canvas.
 *
 * Semantics (A11Y-19): the body is a focusable `role="group"` with
 * aria-roledescription "editable region" — NOT a button, because it is
 * a 2D spatial editing target, not a one-shot activation control. It
 * implements the shared keyboard contract (lib/regionKeyboard.tsx):
 * arrows move, Shift+arrows resize, Delete/Backspace remove, Escape
 * deselects. The resize handle is intentionally a non-focusable
 * pointer-only affordance: the keyboard resize path on the region body
 * and the numeric width/height inputs are its complete equivalents. */
function OptionRegionBox({
  index,
  rect,
  label,
  disabled,
  instructionsId,
  boxRef,
  onRemove,
  onKeyboardGeometry,
  announceSettled,
  onEscapeKey,
  startBoxDrag,
}: {
  index: number;
  rect: number[];
  label: string;
  disabled: boolean;
  instructionsId: string;
  boxRef: (index: number, el: HTMLDivElement | null) => void;
  onRemove: () => void;
  onKeyboardGeometry: (index: number, rect: number[]) => void;
  announceSettled: (text: string) => void;
  onEscapeKey: () => void;
  startBoxDrag: (index: number, kind: "move" | "resize", e: React.PointerEvent) => void;
}) {
  const [x, y, w, h] = rect;
  const { ref: measureRef, size } = useRenderedSize<HTMLDivElement>();
  const plan = planRegionHandles(size?.width ?? 0, size?.height ?? 0);
  const showOverlayRemove = planOverlayRemove(size?.width ?? 0, size?.height ?? 0);
  const name = `Option region ${label}, option ${index + 1}, ${describeRect(rect)}`;

  function onKeyDown(e: React.KeyboardEvent) {
    if (disabled) return;
    if (e.key === "Delete" || e.key === "Backspace") {
      e.preventDefault();
      // Removal is announced by the editor's single removal path, which
      // the overlay and order-list remove buttons also take.
      onRemove();
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      onEscapeKey();
      return;
    }
    const d = arrowKeyDelta(e.key);
    if (!d) return;
    e.preventDefault();
    const next = e.shiftKey
      ? resizeRectSE(rect, d[0], d[1], MIN_SIZE)
      : nudgeRect(rect, d[0], d[1]);
    onKeyboardGeometry(index, next);
    // Coalesced: only the settled final geometry is announced, never a
    // per-keystroke flood (lib/regionKeyboard.tsx).
    announceSettled(
      `Option region ${label} ${e.shiftKey ? "resized" : "moved"} — ${describeRect(next)}.`,
    );
  }

  return (
    <div
      ref={(el) => {
        measureRef.current = el;
        boxRef(index, el);
      }}
      role="group"
      aria-roledescription="editable region"
      tabIndex={disabled ? -1 : 0}
      aria-label={name}
      aria-describedby={instructionsId}
      className="absolute cursor-move border-2 border-sky-600 bg-sky-500/10 focus-visible:outline-2 focus-visible:outline-sky-600 focus-visible:ring-2 focus-visible:ring-sky-800"
      style={{
        left: `${x * 100}%`,
        top: `${y * 100}%`,
        width: `${w * 100}%`,
        height: `${h * 100}%`,
      }}
      onPointerDown={(e) => startBoxDrag(index, "move", e)}
      onKeyDown={onKeyDown}
    >
      <span className="absolute -top-5 left-0 whitespace-nowrap rounded bg-sky-700 px-1 text-[10px] font-medium text-white">
        {label}
      </span>
      {showOverlayRemove ? (
        <button
          type="button"
          aria-label={`Remove option region ${label}`}
          disabled={disabled}
          onPointerDown={(e) => e.stopPropagation()}
          onClick={(e) => {
            e.stopPropagation();
            onRemove();
          }}
          // Inside the region's own top-left corner: left/top 2px in
          // padding-box coordinates places the 16px glyph at outer
          // border-box [4, 20] — center (12, 12) — so the centered 24px
          // hit-slop spans exactly outer [0, 24] × [0, 24]: entirely
          // within the region box. The hit area can never reach adjacent
          // regions or the toolbar chrome above the canvas (the failure
          // of the earlier diagonal-outside placement), and
          // planOverlayRemove only allows rendering when the same-region
          // resize handle's slop is separated on at least one axis.
          className="hit-slop absolute left-0.5 top-0.5 flex h-4 w-4 items-center justify-center rounded-full bg-red-600 text-[10px] leading-none text-white hover:bg-red-700 disabled:opacity-50"
        >
          ×
        </button>
      ) : null}
      {/* Pointer-only resize affordance. Intentionally not focusable:
          the keyboard contract on the region body (Shift+arrows) and
          the numeric width/height inputs are its complete keyboard
          equivalents, and a focusable div pretending to be a button was
          the earlier semantics misuse this replaces. */}
      <span
        aria-hidden="true"
        className="hit-slop absolute -bottom-1 -right-1 h-3 w-3 cursor-nwse-resize rounded-sm border border-sky-700 bg-sky-500"
        style={{
          ...(plan.glyph !== FULL_GLYPH_PX
            ? { width: `${plan.glyph}px`, height: `${plan.glyph}px` }
            : {}),
          ...hitSlopVars(plan),
        }}
        onPointerDown={(e) => startBoxDrag(index, "resize", e)}
      />
    </div>
  );
}

/**
 * Interactive editor for MC option mark-regions over the blank template
 * question-region render. Regions are normalized 0-1 rects; array order
 * maps to the question's ``options`` order. Supports drag-to-move,
 * corner-resize, the shared spatial keyboard contract (arrows move,
 * Shift+arrows resize, Delete removes, Escape deselects — see
 * lib/regionKeyboard.tsx), creation both by pointer drawing and by an
 * Add button that inserts a default keyboard-editable region, precise
 * numeric x/y/width/height inputs per region, remove, reorder, and
 * auto-detect. One polite live region announces creation, movement,
 * resize, deletion, reordering, detection, and validation errors.
 */
export function OptionRegionsEditor({
  previewUrl,
  regions,
  optionLabels,
  disabled,
  onChange,
  onDetect,
}: {
  previewUrl: string;
  regions: OptionRegion[];
  optionLabels: string[];
  disabled: boolean;
  onChange: (regions: OptionRegion[]) => void;
  onDetect: () => Promise<OptionRegion[]>;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [draft, setDraft] = useState<number[] | null>(null);
  const [drawing, setDrawing] = useState(false);
  const [detecting, setDetecting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { announce, announceSettled, announcement } = usePoliteAnnouncer();
  const instructionsId = useId();
  const inputBaseId = useId();
  const boxElsRef = useRef(new Map<number, HTMLDivElement>());
  // Focus placement after creation/removal: a survivor/created box
  // index, or "add" for the Add region button. Removal never abandons
  // focus to <body>.
  const pendingFocusRef = useRef<number | "add" | null>(null);
  const addButtonRef = useRef<HTMLButtonElement | null>(null);

  function regionLabel(index: number): string {
    return optionLabels[index] ?? `#${index + 1}`;
  }

  // Commit-phase ref callback: ref writes are illegal during render,
  // so this stays a stable useCallback rather than an inline prop.
  const registerBox = useCallback((index: number, el: HTMLDivElement | null) => {
    if (el) boxElsRef.current.set(index, el);
    else boxElsRef.current.delete(index);
  }, []);

  // Mirror interactive state into refs so the window pointer listeners
  // subscribe once and never read stale closures mid-drag.
  const dragRef = useRef<DragState | null>(null);
  const draftRef = useRef<number[] | null>(null);
  const regionsRef = useRef(regions);
  const onChangeRef = useRef(onChange);
  useEffect(() => {
    regionsRef.current = regions;
    onChangeRef.current = onChange;
  });

  // Focus placement for created/removed regions once they render.
  useEffect(() => {
    const pending = pendingFocusRef.current;
    if (pending === null) return;
    const el =
      pending === "add" ? addButtonRef.current : boxElsRef.current.get(pending);
    if (el) {
      el.focus();
      pendingFocusRef.current = null;
    }
  }, [regions]);

  function beginDrag(next: DragState | null, nextDraft: number[] | null = null) {
    dragRef.current = next;
    draftRef.current = nextDraft;
    setDraft(nextDraft);
  }

  function toNorm(clientX: number, clientY: number): { x: number; y: number } {
    const el = containerRef.current;
    if (!el) return { x: 0, y: 0 };
    const r = el.getBoundingClientRect();
    return {
      x: r.width > 0 ? (clientX - r.left) / r.width : 0,
      y: r.height > 0 ? (clientY - r.top) / r.height : 0,
    };
  }

  function setRect(index: number, rect: number[]) {
    onChangeRef.current(
      regionsRef.current.map((r, j) => (j === index ? { rect } : r)),
    );
  }

  // React-event-handler variant reading current props directly — the
  // ref-mirrored setRect above exists for the window pointer listeners,
  // which subscribe once; keyboard/numeric handlers re-render per edit
  // and must not touch refs (react-hooks/refs).
  function setRectFromEvent(index: number, rect: number[]) {
    onChange(regions.map((r, j) => (j === index ? { rect } : r)));
  }

  useEffect(() => {
    function onMove(e: PointerEvent) {
      const active = dragRef.current;
      if (!active) return;
      const p = toNorm(e.clientX, e.clientY);
      if (active.kind === "create") {
        const x = clamp(Math.min(active.startX, p.x), 0, 1);
        const y = clamp(Math.min(active.startY, p.y), 0, 1);
        const w = clamp(Math.abs(p.x - active.startX), 0, 1 - x);
        const h = clamp(Math.abs(p.y - active.startY), 0, 1 - y);
        const next = [x, y, w, h];
        draftRef.current = next;
        setDraft(next);
        return;
      }
      const [ox, oy, ow, oh] = active.orig;
      if (active.kind === "move") {
        const w = clamp(ow, MIN_SIZE, 1);
        const h = clamp(oh, MIN_SIZE, 1);
        const x = clamp(ox + (p.x - active.startX), 0, 1 - w);
        const y = clamp(oy + (p.y - active.startY), 0, 1 - h);
        setRect(active.index, [x, y, w, h]);
      } else {
        const w = clamp(ow + (p.x - active.startX), MIN_SIZE, 1 - ox);
        const h = clamp(oh + (p.y - active.startY), MIN_SIZE, 1 - oy);
        setRect(active.index, [ox, oy, w, h]);
      }
    }
    function onUp() {
      const active = dragRef.current;
      const pending = draftRef.current;
      if (active?.kind === "create" && pending) {
        const [x, y, w, h] = pending;
        if (w >= MIN_SIZE && h >= MIN_SIZE) {
          onChangeRef.current([...regionsRef.current, { rect: [x, y, w, h] }]);
        }
      }
      dragRef.current = null;
      draftRef.current = null;
      setDraft(null);
      // Only an actual completed create-drag exits draw mode. Clearing
      // it unconditionally on every window pointerup would make the
      // cancel toggle unusable: the pointerup of the cancel click
      // itself would reset the state the click then re-toggles on.
      if (active?.kind === "create") setDrawing(false);
    }
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
  }, []);

  function startBoxDrag(index: number, kind: "move" | "resize", e: React.PointerEvent) {
    if (disabled) return;
    e.preventDefault();
    e.stopPropagation();
    const p = toNorm(e.clientX, e.clientY);
    beginDrag({ kind, index, startX: p.x, startY: p.y, orig: [...regions[index].rect] });
  }

  function onCanvasPointerDown(e: React.PointerEvent) {
    if (disabled || !drawing) return;
    const p = toNorm(e.clientX, e.clientY);
    beginDrag({ kind: "create", startX: p.x, startY: p.y }, [p.x, p.y, 0, 0]);
  }

  /** Pointer-independent creation path (A11Y-19 item 1): inserts a
   * default-sized region at a cascade position, focuses it, and
   * announces it — immediately keyboard-editable and precisely
   * adjustable through the numeric inputs. */
  function addRegion() {
    const cascade = (regions.length % 5) * 0.04;
    const rect = [clamp(0.05 + cascade, 0, 0.8), clamp(0.05 + cascade, 0, 0.8), 0.12, 0.08];
    pendingFocusRef.current = regions.length;
    onChange([...regions, { rect }]);
    announce(
      `Option region ${regionLabel(regions.length)} created — ${describeRect(rect)}.`,
    );
  }

  function removeRegion(index: number) {
    announce(`Option region ${regionLabel(index)} removed.`);
    // Focus the survivor that shifts into the removed region's position
    // (else the previous one), or the Add region button when none
    // remain — same placement for the keyboard Delete, overlay-×, and
    // order-list remove paths (lib/regionKeyboard.tsx contract).
    pendingFocusRef.current =
      regions.length > 1 ? Math.min(index, regions.length - 2) : "add";
    onChange(regions.filter((_, j) => j !== index));
  }

  function reorderRegion(index: number, delta: number) {
    const next = moveRegion(regions, index, delta);
    if (next === regions) return;
    onChange(next);
    // Positional wording rather than the label restatement: the label
    // the region carried at its old position ceases to exist the moment
    // the array order changes.
    announce(
      `Option region ${regionLabel(index)} moved ${delta < 0 ? "earlier" : "later"} — now ${ordinal(index + delta + 1)} of ${regions.length}. Array order maps to option order.`,
    );
  }

  // Escape exits pointer draw mode. The listener exists only while the
  // mode is active, so it cannot interfere with dialogs or other
  // editors; focus is never moved since draw mode is pointer-driven.
  useEffect(() => {
    if (!drawing) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setDrawing(false);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [drawing]);

  async function handleDetect() {
    setDetecting(true);
    setError(null);
    try {
      const detected = await onDetect();
      onChange(detected);
      announce(
        `Auto-detection replaced the regions — ${detected.length} option region${detected.length === 1 ? "" : "s"} detected.`,
      );
    } catch {
      setError("Auto-detection failed. Adjust the regions manually.");
      announce("Auto-detection failed. Adjust the regions manually.");
    } finally {
      setDetecting(false);
    }
  }

  const mismatch = regions.length !== optionLabels.length;

  return (
    <div className="mt-2 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="secondary" size="xs" className="py-1 border-sky-700 text-sky-700 hover:bg-sky-50"
          disabled={disabled || detecting}
          onClick={() => void handleDetect()}
        >
          {detecting ? "Detecting…" : "Auto-detect regions"}
        </Button>
        <Button
          variant="secondary"
          size="xs"
          className="py-1 border-sky-700 text-sky-700 hover:bg-sky-50"
          disabled={disabled}
          ref={addButtonRef}
          onClick={addRegion}
        >
          Add region
        </Button>
        <Button
          variant="secondary"
          size="xs"
          className={`py-1 ${drawing ? "border-amber-600 text-amber-700 hover:bg-amber-50" : "border-slate-400"}`}
          disabled={disabled}
          onClick={() => setDrawing((v) => !v)}
        >
          {drawing ? "Cancel drawing" : "Draw region with pointer"}
        </Button>
        {drawing ? (
          <span className="text-xs text-amber-700">Drag on the image to draw a region.</span>
        ) : null}
      </div>
      <p id={instructionsId} className="text-xs text-slate-600">
        {REGION_KEYBOARD_INSTRUCTIONS} Coordinates are normalized
        fractions of the question region image (0–1 from its top-left).
      </p>
      <PoliteLiveRegion announcement={announcement} />
      {error ? (
        <InlineError size="xs">{error}</InlineError>
      ) : null}
      {mismatch ? (
        <p className="text-xs text-amber-700">
          {regions.length} region{regions.length === 1 ? "" : "s"} configured but{" "}
          {optionLabels.length} option{optionLabels.length === 1 ? "" : "s"} listed — counts must
          match. Array order maps to option order.
        </p>
      ) : null}
      <div
        ref={containerRef}
        className={`relative inline-block max-w-full select-none ${drawing ? "cursor-crosshair" : ""}`}
        onPointerDown={onCanvasPointerDown}
      >
        <img
          src={previewUrl}
          alt={`Blank template rendering of the question region — ${regions.length} option mark regions overlaid, listed with reorder controls below`}
          className="block max-h-[36rem] w-auto max-w-full rounded border border-slate-300"
          draggable={false}
        />
        {regions.map((r, i) => (
          <OptionRegionBox
            key={i}
            index={i}
            rect={r.rect}
            label={regionLabel(i)}
            disabled={disabled}
            instructionsId={instructionsId}
            boxRef={registerBox}
            onRemove={() => removeRegion(i)}
            onKeyboardGeometry={setRectFromEvent}
            announceSettled={announceSettled}
            onEscapeKey={() => addButtonRef.current?.focus()}
            startBoxDrag={startBoxDrag}
          />
        ))}
        {draft ? (
          <div
            className="pointer-events-none absolute border-2 border-dashed border-amber-600 bg-amber-400/10"
            style={{
              left: `${draft[0] * 100}%`,
              top: `${draft[1] * 100}%`,
              width: `${draft[2] * 100}%`,
              height: `${draft[3] * 100}%`,
            }}
          />
        ) : null}
      </div>
      {regions.length > 0 ? (
        <ul className="flex flex-wrap items-start gap-2" aria-label="Option region order">
          {regions.map((r, i) => {
            const label = regionLabel(i);
            const prefix = `${inputBaseId}-region-${i}`;
            const commitRect = (part: 0 | 1 | 2 | 3) => (v: number) => {
              const candidate = [...r.rect] as Rect;
              candidate[part] = v;
              const result = validateRegionRect(candidate);
              if ("error" in result) return;
              setRectFromEvent(i, result.rect);
              announce(`Option region ${label} geometry updated — ${describeRect(result.rect)}.`);
            };
            const validateWith = (part: 0 | 1 | 2 | 3) => (v: number): string | null => {
              const candidate = [...r.rect] as Rect;
              candidate[part] = v;
              const result = validateRegionRect(candidate);
              return "error" in result ? result.error : null;
            };
            return (
              <li
                key={i}
                className="rounded border border-slate-300 bg-white px-1.5 py-1 text-xs"
              >
                <div className="flex items-center gap-1">
                  <span className="font-medium">{label}</span>
                  <button
                    type="button"
                    aria-label={`Move option ${label} earlier`}
                    disabled={disabled || i === 0}
                    onClick={() => reorderRegion(i, -1)}
                    className="inline-flex min-h-6 min-w-6 items-center justify-center rounded px-1 text-slate-600 hover:bg-slate-100 disabled:opacity-30"
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    aria-label={`Move option ${label} later`}
                    disabled={disabled || i === regions.length - 1}
                    onClick={() => reorderRegion(i, 1)}
                    className="inline-flex min-h-6 min-w-6 items-center justify-center rounded px-1 text-slate-600 hover:bg-slate-100 disabled:opacity-30"
                  >
                    ↓
                  </button>
                  <button
                    type="button"
                    aria-label={`Remove option region ${label}`}
                    disabled={disabled}
                    onClick={() => removeRegion(i)}
                    className="inline-flex min-h-6 min-w-6 items-center justify-center rounded px-1 text-red-700 hover:bg-red-50 disabled:opacity-30"
                  >
                    ×
                  </button>
                </div>
                {/* Numeric geometry (A11Y-19 item 2): the precise
                    non-spatial editing path, in the same normalized 0–1
                    coordinates the keyboard contract moves in. */}
                <div className="mt-1 flex flex-wrap items-start gap-2">
                  <CoordinateInput
                    id={`${prefix}-x`}
                    label={`X (0–1) option ${label}`}
                    value={r.rect[0]}
                    disabled={disabled}
                    validate={validateWith(0)}
                    onCommit={commitRect(0)}
                    onValidationError={(msg) =>
                      announce(`Option region ${label}: ${msg}`)
                    }
                  />
                  <CoordinateInput
                    id={`${prefix}-y`}
                    label={`Y (0–1) option ${label}`}
                    value={r.rect[1]}
                    disabled={disabled}
                    validate={validateWith(1)}
                    onCommit={commitRect(1)}
                    onValidationError={(msg) =>
                      announce(`Option region ${label}: ${msg}`)
                    }
                  />
                  <CoordinateInput
                    id={`${prefix}-w`}
                    label={`Width (0–1) option ${label}`}
                    value={r.rect[2]}
                    disabled={disabled}
                    validate={validateWith(2)}
                    onCommit={commitRect(2)}
                    onValidationError={(msg) =>
                      announce(`Option region ${label}: ${msg}`)
                    }
                  />
                  <CoordinateInput
                    id={`${prefix}-h`}
                    label={`Height (0–1) option ${label}`}
                    value={r.rect[3]}
                    disabled={disabled}
                    validate={validateWith(3)}
                    onCommit={commitRect(3)}
                    onValidationError={(msg) =>
                      announce(`Option region ${label}: ${msg}`)
                    }
                  />
                </div>
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}
