import type { ComponentPropsWithRef } from "react";
import { Link, type LinkProps } from "react-router";
import { twMerge } from "tailwind-merge";

/**
 * Shared inline-link styling (WCAG 1.4.1): links inside prose and other
 * inline contexts must be visually distinguishable without relying on
 * color alone, so the underline is permanent rather than hover-only.
 * Use for genuine links; navigation items, disclosure controls, and
 * action-like elements styled as links are NOT this component — use a
 * Button variant or the existing navigation patterns instead.
 */
export const INLINE_LINK_CLASS =
  "text-sky-700 underline underline-offset-2 hover:text-sky-900 focus-visible:outline-2 focus-visible:outline-sky-600";

export type InlineLinkProps = ComponentPropsWithRef<"a">;

/** External/anchor inline link with standardized accessible styling. */
export function InlineLink({ className, children, ref, ...props }: InlineLinkProps) {
  return (
    <a ref={ref} className={twMerge(INLINE_LINK_CLASS, className)} {...props}>
      {children}
    </a>
  );
}

/** React-Router inline link with the same standardized styling. */
export function InlineRouterLink({ className, children, ...props }: LinkProps) {
  return (
    <Link className={twMerge(INLINE_LINK_CLASS, className)} {...props}>
      {children}
    </Link>
  );
}
