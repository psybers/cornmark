import { useEffect, useRef } from "react";

import { Button } from "./Button";

export const MATRIX_PAGE_SIZE = 50;

export function totalMatrixPages(count: number, pageSize = MATRIX_PAGE_SIZE): number {
  return Math.max(1, Math.ceil(count / pageSize));
}

export function MatrixPagination({
  page,
  count,
  itemLabel,
  onPageChange,
  pageSize = MATRIX_PAGE_SIZE,
  focusOnPageChange = true,
}: {
  page: number;
  count: number;
  itemLabel: string;
  onPageChange: (page: number) => void;
  pageSize?: number;
  focusOnPageChange?: boolean;
}) {
  const totalPages = totalMatrixPages(count, pageSize);
  const currentPage = Math.min(Math.max(1, page), totalPages);
  const previousRef = useRef<HTMLButtonElement>(null);
  const nextRef = useRef<HTMLButtonElement>(null);
  const statusRef = useRef<HTMLSpanElement>(null);
  const pendingDirection = useRef<"previous" | "next" | null>(null);

  useEffect(() => {
    const direction = pendingDirection.current;
    pendingDirection.current = null;
    if (!direction || !focusOnPageChange) return;
    const activated = direction === "next" ? nextRef.current : previousRef.current;
    const alternate = direction === "next" ? previousRef.current : nextRef.current;
    const target =
      activated && !activated.disabled
        ? activated
        : alternate && !alternate.disabled
          ? alternate
          : statusRef.current;
    target?.focus();
  }, [currentPage, totalPages, focusOnPageChange]);

  function changePage(nextPage: number, direction: "previous" | "next") {
    pendingDirection.current = direction;
    onPageChange(nextPage);
  }

  return (
    <div className="flex items-center gap-3 text-sm">
      <Button variant="secondary" size="sm"
        ref={previousRef}
        disabled={currentPage <= 1}
        onClick={() => changePage(currentPage - 1, "previous")}
      >
        ← Previous
      </Button>
      <span ref={statusRef} role="status" tabIndex={-1}>
        Page {currentPage} of {totalPages} ({count} {itemLabel})
      </span>
      <Button variant="secondary" size="sm"
        ref={nextRef}
        disabled={currentPage >= totalPages}
        onClick={() => changePage(currentPage + 1, "next")}
      >
        Next →
      </Button>
    </div>
  );
}
