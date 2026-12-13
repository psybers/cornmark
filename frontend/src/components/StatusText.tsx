import type { ReactNode } from "react";

/**
 * Shared live-region status text (WCAG 4.1.3 Status Messages).
 *
 * Renders visible status text inside a live region so meaningful state
 * transitions — save started/completed/failed, upload progress, job
 * completion — are announced by screen readers without moving focus.
 *
 * Use `tone="polite"` (role="status") for ordinary completion/progress and
 * `tone="assertive"` (role="alert") sparingly, only for errors or conflicts
 * requiring immediate attention. Because the visible text IS the live
 * region, the two never drift out of sync. Mount the region with empty
 * content and update the text in place; avoid rapidly re-mounting, which
 * causes noisy re-announcements.
 */
interface StatusTextProps {
  children: ReactNode;
  tone?: "polite" | "assertive";
  className?: string;
  id?: string;
  /** Use a span inside buttons, paragraphs, table rows, and other
   * phrasing-content contexts; standalone status text remains a paragraph. */
  as?: "p" | "span";
}

export function StatusText({
  children,
  tone = "polite",
  className = "",
  id,
  as: Component = "p",
}: StatusTextProps) {
  return (
    <Component
      id={id}
      role={tone === "assertive" ? "alert" : "status"}
      className={className}
    >
      {children}
    </Component>
  );
}
