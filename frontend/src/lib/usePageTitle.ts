import { useEffect } from "react";

/**
 * Set the document title while the page is mounted (WCAG 2.4.2 — pages
 * must have descriptive titles, not just the app name). Restores the
 * previous title on unmount.
 */
export function usePageTitle(title: string) {
  useEffect(() => {
    const previous = document.title;
    document.title = `CornMark — ${title}`;
    return () => {
      document.title = previous;
    };
  }, [title]);
}
