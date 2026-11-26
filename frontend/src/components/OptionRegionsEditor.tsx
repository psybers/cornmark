import { useEffect, useRef, useState } from "react";

/** One option mark-region: normalized ``[x, y, w, h]`` inside the region image. */
export interface OptionRegion {
  rect: number[];
  [key: string]: unknown;
}

type DragState =
  | { kind: "move" | "resize"; index: number; startX: number; startY: number; orig: number[] }
  | { kind: "create"; startX: number; startY: number };

const MIN_SIZE = 0.01;

function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v));
}

/**
 * Interactive editor for MC option mark-regions over the blank template
 * question-region render. Regions are normalized 0-1 rects; array order
 * maps to the question's ``options`` order. Supports drag-to-move,
 * corner-resize, add (drag on image), remove, and auto-detect.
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
  const [drag, setDrag] = useState<DragState | null>(null);
  const [draft, setDraft] = useState<number[] | null>(null);
  const [adding, setAdding] = useState(false);
  const [detecting, setDetecting] = useState(false);
  const [error, setError] = useState<string | null>(null);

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
    onChange(regions.map((r, j) => (j === index ? { rect } : r)));
  }

  useEffect(() => {
    if (!drag) return;
    const active = drag;
    function onMove(e: PointerEvent) {
      const p = toNorm(e.clientX, e.clientY);
      if (active.kind === "create") {
        const x = clamp(Math.min(active.startX, p.x), 0, 1);
        const y = clamp(Math.min(active.startY, p.y), 0, 1);
        const w = clamp(Math.abs(p.x - active.startX), 0, 1 - x);
        const h = clamp(Math.abs(p.y - active.startY), 0, 1 - y);
        setDraft([x, y, w, h]);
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
      if (active.kind === "create" && draft) {
        const [x, y, w, h] = draft;
        if (w >= MIN_SIZE && h >= MIN_SIZE) {
          onChange([...regions, { rect: [x, y, w, h] }]);
        }
      }
      setDrag(null);
      setDraft(null);
      setAdding(false);
    }
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [drag, draft, regions]);

  function startBoxDrag(index: number, kind: "move" | "resize", e: React.PointerEvent) {
    if (disabled) return;
    e.preventDefault();
    e.stopPropagation();
    const p = toNorm(e.clientX, e.clientY);
    setDrag({ kind, index, startX: p.x, startY: p.y, orig: [...regions[index].rect] });
  }

  function onCanvasPointerDown(e: React.PointerEvent) {
    if (disabled || !adding) return;
    const p = toNorm(e.clientX, e.clientY);
    setDraft([p.x, p.y, 0, 0]);
    setDrag({ kind: "create", startX: p.x, startY: p.y });
  }

  async function handleDetect() {
    setDetecting(true);
    setError(null);
    try {
      const detected = await onDetect();
      onChange(detected);
    } catch {
      setError("Auto-detection failed. Adjust the regions manually.");
    } finally {
      setDetecting(false);
    }
  }

  const mismatch = regions.length !== optionLabels.length;

  return (
    <div className="mt-2 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={disabled || detecting}
          onClick={() => void handleDetect()}
          className="rounded border border-sky-700 px-2 py-1 text-xs font-medium text-sky-700 hover:bg-sky-50 disabled:opacity-50"
        >
          {detecting ? "Detecting…" : "Auto-detect regions"}
        </button>
        <button
          type="button"
          disabled={disabled}
          onClick={() => setAdding((v) => !v)}
          className={`rounded border px-2 py-1 text-xs font-medium disabled:opacity-50 ${
            adding
              ? "border-amber-600 text-amber-700"
              : "border-slate-400 text-slate-700 hover:bg-slate-50"
          }`}
        >
          {adding ? "Cancel add" : "Add region"}
        </button>
        {adding ? (
          <span className="text-xs text-amber-700">Drag on the image to draw a region.</span>
        ) : null}
      </div>
      {error ? (
        <p role="alert" className="text-xs text-red-700">
          {error}
        </p>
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
        className={`relative inline-block max-w-full select-none ${adding ? "cursor-crosshair" : ""}`}
        onPointerDown={onCanvasPointerDown}
      >
        <img
          src={previewUrl}
          alt="Question region on the blank template"
          className="block max-h-96 w-auto rounded border border-slate-300"
          draggable={false}
        />
        {regions.map((r, i) => {
          const [x, y, w, h] = r.rect;
          const label = optionLabels[i] ?? `#${i + 1}`;
          return (
            <div
              key={i}
              role="button"
              aria-label={`Option region ${label}`}
              className="absolute cursor-move border-2 border-sky-600 bg-sky-500/10"
              style={{
                left: `${x * 100}%`,
                top: `${y * 100}%`,
                width: `${w * 100}%`,
                height: `${h * 100}%`,
              }}
              onPointerDown={(e) => startBoxDrag(i, "move", e)}
            >
              <span className="absolute -top-5 left-0 whitespace-nowrap rounded bg-sky-700 px-1 text-[10px] font-medium text-white">
                {label}
              </span>
              <button
                type="button"
                aria-label={`Remove option region ${label}`}
                disabled={disabled}
                onPointerDown={(e) => e.stopPropagation()}
                onClick={(e) => {
                  e.stopPropagation();
                  onChange(regions.filter((_, j) => j !== i));
                }}
                className="absolute -right-2 -top-2 flex h-4 w-4 items-center justify-center rounded-full bg-red-600 text-[10px] leading-none text-white hover:bg-red-700 disabled:opacity-50"
              >
                ×
              </button>
              <span
                role="button"
                aria-label={`Resize option region ${label}`}
                className="absolute -bottom-1 -right-1 h-3 w-3 cursor-nwse-resize rounded-sm border border-sky-700 bg-sky-500"
                onPointerDown={(e) => startBoxDrag(i, "resize", e)}
              />
            </div>
          );
        })}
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
    </div>
  );
}
