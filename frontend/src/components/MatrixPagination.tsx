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
}: {
  page: number;
  count: number;
  itemLabel: string;
  onPageChange: (page: number) => void;
  pageSize?: number;
}) {
  const totalPages = totalMatrixPages(count, pageSize);
  const currentPage = Math.min(Math.max(1, page), totalPages);
  return (
    <div className="flex items-center gap-3 text-sm">
      <Button variant="secondary" size="sm"
        disabled={currentPage <= 1}
        onClick={() => onPageChange(currentPage - 1)}
      >
        ← Previous
      </Button>
      <span>
        Page {currentPage} of {totalPages} ({count} {itemLabel})
      </span>
      <Button variant="secondary" size="sm"
        disabled={currentPage >= totalPages}
        onClick={() => onPageChange(currentPage + 1)}
      >
        Next →
      </Button>
    </div>
  );
}
