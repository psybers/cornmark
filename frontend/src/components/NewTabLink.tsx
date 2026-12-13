import type { ComponentProps } from "react";
import { twMerge } from "tailwind-merge";

import { INLINE_LINK_CLASS } from "./InlineLink";

/**
 * Link that opens in a new tab with the shared inline-link styling. The arrow gives sighted users a compact
 * visual cue, while the visually hidden text makes the context change part
 * of the accessible name for screen-reader users.
 */
export function NewTabLink({ children, className, ...props }: ComponentProps<"a">) {
  return (
    <a
      {...props}
      target="_blank"
      rel="noopener noreferrer"
      className={twMerge(INLINE_LINK_CLASS, className)}
    >
      {children}
      <span aria-hidden="true" className="ml-0.5 text-[0.8em]">
        ↗
      </span>
      {" "}
      <span className="sr-only">opens in a new tab</span>
    </a>
  );
}
