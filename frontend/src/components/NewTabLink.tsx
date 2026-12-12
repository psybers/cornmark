import type { ComponentProps } from "react";

/**
 * Link that opens in a new tab. The arrow gives sighted users a compact
 * visual cue, while the visually hidden text makes the context change part
 * of the accessible name for screen-reader users.
 */
export function NewTabLink({ children, ...props }: ComponentProps<"a">) {
  return (
    <a {...props} target="_blank" rel="noopener noreferrer">
      {children}
      <span aria-hidden="true" className="ml-0.5 text-[0.8em]">
        ↗
      </span>
      {" "}
      <span className="sr-only">opens in a new tab</span>
    </a>
  );
}
