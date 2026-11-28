/**
 * Click-to-zoom wrapper for bundled UI screenshots (landing-page showcase
 * and help-article images).
 *
 * The thumbnail renders inside a button that shows a centered zoom badge
 * on hover/focus. Clicking opens a full-window dialog with the image at
 * readable size; Escape, the close button, or a click on the dark backdrop
 * (not the image itself) dismisses it. Open and close are animated with
 * opacity/scale transitions — the dialog stays mounted for the close
 * transition before unmounting.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import type { ComponentProps } from "react";

/** Matches the close transition duration below. */
const CLOSE_MS = 180;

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

interface LightboxProps {
  src: string;
  alt: string;
  /** True while the close transition plays; the parent unmounts after it. */
  closing: boolean;
  onClose: () => void;
}

function ScreenshotLightbox({ src, alt, closing, onClose }: LightboxProps) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const [entered, setEntered] = useState(false);

  useEffect(() => {
    const previousFocus = document.activeElement as HTMLElement | null;
    const raf = requestAnimationFrame(() => setEntered(true));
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
      cancelAnimationFrame(raf);
      window.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
      previousFocus?.focus?.();
    };
  }, [onClose]);

  const visible = entered && !closing;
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
        src={src}
        alt=""
        className={`max-h-full max-w-full rounded-lg object-contain shadow-2xl transition-all duration-200 ease-out motion-reduce:transition-none ${
          visible ? "scale-100 opacity-100" : "scale-95 opacity-0"
        }`}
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

  useEffect(() => {
    if (state !== "closing") return;
    const timer = window.setTimeout(() => setState("closed"), CLOSE_MS + 80);
    return () => window.clearTimeout(timer);
  }, [state]);

  const close = useCallback(() => {
    setState((current) => (current === "open" ? "closing" : current));
  }, []);

  if (typeof src !== "string" || src === "") {
    return <img src={src} alt={alt} className={className} {...imgProps} />;
  }

  return (
    <>
      <button
        type="button"
        onClick={() => setState("open")}
        aria-label={alt ? `Enlarge image: ${alt}` : "Enlarge image"}
        className={`group relative inline-block max-w-full cursor-zoom-in rounded-lg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-600 ${buttonClassName ?? ""}`}
      >
        <img
          src={src}
          alt={alt}
          loading="lazy"
          className={`block max-w-full transition-transform duration-300 group-hover:scale-[1.02] motion-reduce:transition-none ${className ?? ""}`}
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
          closing={state === "closing"}
          onClose={close}
        />
      )}
    </>
  );
}
