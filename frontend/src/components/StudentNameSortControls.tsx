import { Button } from "./Button";
import {
  studentNameDirectionLabel,
  studentNameFormatLabel,
  studentNameSortDescending,
  studentNameSortFormat,
  toggleStudentNameSortDirection,
  withStudentNameSortFormat,
  type StudentNameFormat,
  type StudentNameSort,
} from "../lib/studentNameSort";

export function ColumnSortArrow({
  direction,
}: {
  direction: "ascending" | "descending" | "none";
}) {
  if (direction === "none") {
    return (
      <svg aria-hidden="true" viewBox="0 0 10 10" className="h-2.5 w-2.5 shrink-0 fill-current">
        <path d="M5 0l4 4H1Z" />
        <path d="M5 10L1 6h8Z" />
      </svg>
    );
  }
  return (
    <svg aria-hidden="true" viewBox="0 0 10 6" className="h-1.5 w-2.5 shrink-0 fill-current">
      {direction === "descending" ? <path d="M0 0h10L5 6Z" /> : <path d="M5 0l5 6H0Z" />}
    </svg>
  );
}

export function StudentNameSortHeaderControls({
  label,
  sort,
  onSortChange,
  className,
  buttonClassName,
  active = true,
}: {
  label: string;
  sort: StudentNameSort;
  onSortChange: (sort: StudentNameSort) => void;
  className?: string;
  buttonClassName?: string;
  active?: boolean;
}) {
  const format = studentNameSortFormat(sort);
  const formatLabel = studentNameFormatLabel(format);
  const nextFormat: StudentNameFormat = format === "first_last" ? "last_first" : "first_last";
  const nextFormatLabel = studentNameFormatLabel(nextFormat);
  const visibleFormatLabel = format === "first_last" ? "First last" : "Last, first";
  const directionLabel = studentNameDirectionLabel(sort);
  const directionAction = active ? toggleStudentNameSortDirection(sort) : sort;
  const directionDescription = active
    ? `${label}, sorted by ${formatLabel}, ${directionLabel}. Activate to sort ${studentNameDirectionLabel(directionAction)}`
    : `${label}, not sorted. Activate to sort by ${formatLabel}, ${directionLabel}`;
  const formatDescription = active
    ? `Name format: ${formatLabel}. Activate to use ${nextFormatLabel}`
    : `${label}, not sorted. Activate to sort by ${nextFormatLabel}, ${directionLabel}`;

  return (
    <span className={className}>
      <Button
        variant="text"
        size="xs"
        type="button"
        aria-label={directionDescription}
        className={buttonClassName}
        onClick={() => onSortChange(directionAction)}
      >
        <span>{label}</span>
        <ColumnSortArrow
          direction={active ? (studentNameSortDescending(sort) ? "descending" : "ascending") : "none"}
        />
      </Button>
      <Button
        variant="text"
        size="xs"
        type="button"
        aria-label={formatDescription}
        className={buttonClassName}
        onClick={() => onSortChange(withStudentNameSortFormat(sort, nextFormat))}
      >
        {visibleFormatLabel}
      </Button>
    </span>
  );
}
