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

const BASE_CLASS =
  "rounded font-medium disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-sky-600";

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
  xs: "px-2 py-0.5 text-xs",
  sm: "px-3 py-1 text-sm",
  md: "px-3 py-1.5 text-sm",
  lg: "px-4 py-2 text-sm",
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
