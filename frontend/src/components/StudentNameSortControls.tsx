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

export function StudentNameSortHeaderButton({
  label,
  sort,
  onClick,
  className,
}: {
  label: string;
  sort: StudentNameSort;
  onClick: () => void;
  className?: string;
}) {
  const format = studentNameFormatLabel(studentNameSortFormat(sort));
  return (
    <Button
      variant="text"
      size="xs"
      type="button"
      aria-label={`${label}, sorted by ${format}, ${studentNameDirectionLabel(sort)}. Activate to sort ${
        studentNameDirectionLabel(toggleStudentNameSortDirection(sort))
      }`}
      className={className}
      onClick={onClick}
    >
      <span>{label}</span>
      <svg aria-hidden="true" viewBox="0 0 10 6" className="h-1.5 w-2.5 shrink-0 fill-current">
        {studentNameSortDescending(sort) ? <path d="M0 0h10L5 6Z" /> : <path d="M5 0l5 6H0Z" />}
      </svg>
    </Button>
  );
}

export function StudentNameFormatSelect({
  sort,
  onChange,
  labelClassName = "text-sm",
  selectClassName = "mt-1 block rounded border border-slate-300 px-2 py-1",
}: {
  sort: StudentNameSort;
  onChange: (sort: StudentNameSort) => void;
  labelClassName?: string;
  selectClassName?: string;
}) {
  return (
    <label className={labelClassName}>
      <span className="font-medium text-slate-700">Sort names by</span>
      <select
        className={selectClassName}
        value={studentNameSortFormat(sort)}
        onChange={(e) =>
          onChange(withStudentNameSortFormat(sort, e.target.value as StudentNameFormat))
        }
      >
        <option value="first_last">First last</option>
        <option value="last_first">Last, first</option>
      </select>
    </label>
  );
}
