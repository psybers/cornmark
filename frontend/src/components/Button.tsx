import type { ButtonHTMLAttributes } from "react";

export type ButtonVariant = "primary" | "secondary" | "danger" | "subtle";
export type ButtonSize = "xs" | "sm" | "md" | "lg";

const BASE_CLASS =
  "rounded font-medium disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-sky-600";

const VARIANT_CLASS: Record<ButtonVariant, string> = {
  primary: "bg-sky-700 text-white hover:bg-sky-800",
  secondary: "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50",
  danger: "bg-red-700 text-white hover:bg-red-800",
  subtle: "text-slate-700 hover:bg-slate-100",
};

const SIZE_CLASS: Record<ButtonSize, string> = {
  xs: "px-3 py-1 text-xs",
  sm: "px-3 py-1 text-sm",
  md: "px-3 py-1.5 text-sm",
  lg: "px-4 py-2 text-sm",
};

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
}

/** Shared action button with standardized color, sizing, and focus treatment. */
export function Button({
  variant = "primary",
  size = "md",
  type = "button",
  className = "",
  children,
  ...props
}: ButtonProps) {
  const classes = [BASE_CLASS, VARIANT_CLASS[variant], SIZE_CLASS[size], className]
    .filter(Boolean)
    .join(" ");
  return (
    <button type={type} className={classes} {...props}>
      {children}
    </button>
  );
}
