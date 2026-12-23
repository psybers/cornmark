import type { ComponentPropsWithRef } from "react";
import { twMerge } from "tailwind-merge";

export type ButtonVariant =
  | "primary"
  | "secondary"
  | "danger"
  | "subtle"
  | "warning"
  | "emphasis"
  | "success"
  | "text"
  | "textDanger";
export type ButtonSize = "xs" | "sm" | "md" | "lg";

// A11Y-17 (WCAG 2.2 SC 2.5.8): every rendered Button keeps a target of at
// least 24×24 CSS px. The flex centering keeps short labels centered when
// the min-width/min-height constraints grow the box beyond its content
// size; per-size min-h/min-w enforce the floor even when a call-site
// className override shrinks the padding (twMerge resolves padding
// conflicts in favor of the override, but the min constraints still hold).
const BASE_CLASS =
  "inline-flex items-center justify-center rounded font-medium disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-sky-600";

const VARIANT_CLASS: Record<ButtonVariant, string> = {
  primary: "bg-sky-700 text-white hover:bg-sky-800",
  secondary: "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50",
  danger: "bg-red-700 text-white hover:bg-red-800",
  subtle: "text-slate-700 hover:bg-slate-100",
  // Caution/attention action (e.g. overwriting a conflicting server version).
  warning: "bg-amber-700 text-white hover:bg-amber-800",
  // Neutral high-emphasis action (e.g. "Save & next ungraded", compact
  // export recovery): visually distinct from the sky primary and the
  // outlined secondary.
  emphasis: "bg-slate-700 text-white hover:bg-slate-800",
  // Positive confirmation actions (e.g. confirming OCR match suggestions).
  success: "bg-emerald-700 text-white hover:bg-emerald-800",
  // Compact text-level actions in dense rows and toolbars (A11Y-28). These
  // share the subtle treatment — colored text with padding and a hover
  // background — so they read as buttons rather than being misrepresented
  // as links; the underline-free text plus hover fill is the standardized
  // replacement for one-off colored-text hover-only-underline classes.
  text: "text-sky-700 hover:bg-sky-100",
  textDanger: "text-red-700 hover:bg-red-100",
};

const SIZE_CLASS: Record<ButtonSize, string> = {
  // 24×24 CSS px floor (A11Y-17): xs text/line height plus its padding is
  // ~20px tall, and single-glyph labels are narrower than 24px, so both
  // axes carry explicit minimums. sm/md/lg already exceed 24px in height
  // from padding alone but keep the same explicit floor so padding
  // overrides cannot quietly shrink a target below the minimum.
  xs: "min-h-6 min-w-6 px-2 py-0.5 text-xs",
  sm: "min-h-6 min-w-6 px-3 py-1 text-sm",
  md: "min-h-6 min-w-6 px-3 py-1.5 text-sm",
  lg: "min-h-6 min-w-6 px-4 py-2 text-sm",
};

export interface ButtonProps extends ComponentPropsWithRef<"button"> {
  variant?: ButtonVariant;
  size?: ButtonSize;
}

/** Shared action button with standardized color, sizing, and focus treatment. */
export function Button({
  variant = "primary",
  size = "md",
  type = "button",
  className,
  children,
  ref,
  ...props
}: ButtonProps) {
  const classes = twMerge(BASE_CLASS, VARIANT_CLASS[variant], SIZE_CLASS[size], className);
  return (
    <button ref={ref} type={type} className={classes} {...props}>
      {children}
    </button>
  );
}
