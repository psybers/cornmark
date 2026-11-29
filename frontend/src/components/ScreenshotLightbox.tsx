/**
 * Click-to-zoom wrapper for bundled UI screenshots (landing-page showcase
 * and help-article images).
 *
 * The thumbnail renders inside a button that shows a centered zoom badge
 * on hover/focus. Clicking opens a full-window dialog with the image at
 * readable size; Escape, the close button, or a click on the dark backdrop
 * (not the image itself) dismisses it.
 *
 * The preview animates as a zoom: on open the image starts at the
 * thumbnail's on-screen box and expands to its final centered size, and
 * on close it shrinks back into the thumbnail before unmounting. The
 * thumbnail's bounding box is captured at click time and passed to the
 * dialog as `originRect`; body scroll is locked while open so the box
 * stays valid for the close animation.
 */

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type { ComponentProps } from "react";

/** Matches the close transition duration below. */
const CLOSE_MS = 180;
const ZOOM_MS = 200;
const EASING = "cubic-bezier(0.22, 1, 0.36, 1)";

/** Viewport-space rectangle of the thumbnail the zoom originates from. */
export interface OriginRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

function ZoomIcon() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className="h-5 w-5"
    >
      <circle cx="11" cy="11" r="7" />
      <path d="m21 21-4.3-4.3" />
    </svg>
  );
}

function CloseIcon() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      className="h-5 w-5"
    >
      <path d="M18 6 6 18M6 6l12 12" />
    </svg>
  );
}

/**
 * Transform that maps the image's laid-out box onto the thumbnail box:
 * uniform-per-axis scale about the element center plus the center delta.
 * Returns null when either box has no measurable size (e.g. jsdom).
 */
function thumbnailTransform(
  img: { left: number; top: number; width: number; height: number },
  thumb: OriginRect,
): string | null {
  if (!img.width || !img.height || !thumb.width || !thumb.height) return null;
  const sx = thumb.width / img.width;
  const sy = thumb.height / img.height;
  const dx = thumb.left + thumb.width / 2 - (img.left + img.width / 2);
  const dy = thumb.top + thumb.height / 2 - (img.top + img.height / 2);
  return `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})`;
}

interface LightboxProps {
  src: string;
  alt: string;
  /** Thumbnail box captured when the zoom was triggered. */
  originRect: OriginRect | null;
  /** True while the close transition plays; the parent unmounts after it. */
  closing: boolean;
  onClose: () => void;
}

function ScreenshotLightbox({
  src,
  alt,
  originRect,
  closing,
  onClose,
}: LightboxProps) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const [entered, setEntered] = useState(false);
  const [animate, setAnimate] = useState(false);
  const [thumbTransform, setThumbTransform] = useState<string | null>(null);
  const reduceMotion = useRef(false);

  useLayoutEffect(() => {
    reduceMotion.current =
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    const img = imgRef.current;
    if (img && originRect) {
      const transform = thumbnailTransform(
        img.getBoundingClientRect(),
        originRect,
      );
      if (transform) setThumbTransform(transform);
    }
    // Double rAF: let one frame paint at the thumbnail box before
    // transitioning to the final layout, otherwise the open zoom is skipped.
    const raf = requestAnimationFrame(() =>
      requestAnimationFrame(() => {
        setEntered(true);
        if (!reduceMotion.current) setAnimate(true);
      }),
    );
    return () => cancelAnimationFrame(raf);
  }, [originRect]);

  useEffect(() => {
    const previousFocus = document.activeElement as HTMLElement | null;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
        return;
      }
      if (event.key !== "Tab") return;
      const root = dialogRef.current;
      if (!root) return;
      const items = Array.from(root.querySelectorAll<HTMLElement>("button"));
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      if (!first || !last) {
        event.preventDefault();
        return;
      }
      if (active === root) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      } else if (event.shiftKey && active === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus();
      } else if (!root.contains(active)) {
        event.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    dialogRef.current?.focus();
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
      previousFocus?.focus?.();
    };
  }, [onClose]);

  // While entering or leaving, the image sits at the thumbnail box; once
  // entered it rests at its natural layout position (transform: none).
  const atThumbnail = thumbTransform !== null && (!entered || closing);
  const visible = entered && !closing;
  const imgStyle = {
    transform: atThumbnail ? thumbTransform : "none",
    opacity: visible ? 1 : 0,
    transition: animate
      ? `transform ${ZOOM_MS}ms ${EASING}, opacity ${ZOOM_MS}ms ease-out`
      : "none",
  };

  return (
    <div
      ref={dialogRef}
      role="dialog"
      aria-modal="true"
      aria-label={alt || "Screenshot preview"}
      tabIndex={-1}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
      className={`fixed inset-0 z-50 flex items-center justify-center bg-slate-950/85 p-4 backdrop-blur-sm transition-opacity duration-200 focus:outline-none motion-reduce:transition-none sm:p-8 ${
        visible ? "opacity-100" : "opacity-0"
      }`}
    >
      <button
        type="button"
        onClick={onClose}
        aria-label="Close preview"
        className="absolute right-4 top-4 flex h-10 w-10 items-center justify-center rounded-full bg-white/10 text-white transition-colors hover:bg-white/20 focus-visible:outline-2 focus-visible:outline-white"
      >
        <CloseIcon />
      </button>
      <img
        ref={imgRef}
        src={src}
        alt=""
        style={imgStyle}
        className="max-h-full max-w-full rounded-lg object-contain shadow-2xl"
      />
    </div>
  );
}

export interface ZoomableImageProps extends ComponentProps<"img"> {
  /** Extra classes for the wrapping button (layout only). */
  buttonClassName?: string;
}

export function ZoomableImage({
  src,
  alt = "",
  className,
  buttonClassName,
  ...imgProps
}: ZoomableImageProps) {
  const [state, setState] = useState<"closed" | "open" | "closing">("closed");
  const [originRect, setOriginRect] = useState<OriginRect | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (state !== "closing") return;
    const timer = window.setTimeout(() => setState("closed"), CLOSE_MS + 80);
    return () => window.clearTimeout(timer);
  }, [state]);

  const close = useCallback(() => {
    setState((current) => (current === "open" ? "closing" : current));
  }, []);

  const open = useCallback(() => {
    const rect = triggerRef.current?.getBoundingClientRect();
    setOriginRect(
      rect
        ? {
            left: rect.left,
            top: rect.top,
            width: rect.width,
            height: rect.height,
          }
        : null,
    );
    setState("open");
  }, []);

  if (typeof src !== "string" || src === "") {
    return <img src={src} alt={alt} className={className} {...imgProps} />;
  }

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={open}
        aria-label={alt ? `Enlarge image: ${alt}` : "Enlarge image"}
        className={`group relative inline-block max-w-full cursor-zoom-in rounded-lg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${buttonClassName ?? ""}`}
      >
        <img
          src={src}
          alt={alt}
          loading="lazy"
          className={`block max-w-full ${className ?? ""}`}
          {...imgProps}
        />
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 flex items-center justify-center opacity-0 transition-opacity duration-200 group-hover:opacity-100 group-focus-visible:opacity-100"
        >
          <span className="flex h-12 w-12 items-center justify-center rounded-full bg-slate-950/60 text-white ring-1 ring-white/30 backdrop-blur-sm">
            <ZoomIcon />
          </span>
        </span>
      </button>
      {state !== "closed" && (
        <ScreenshotLightbox
          src={src}
          alt={alt}
          originRect={originRect}
          closing={state === "closing"}
          onClose={close}
        />
      )}
    </>
  );
}
