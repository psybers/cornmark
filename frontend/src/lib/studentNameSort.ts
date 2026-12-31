export type StudentNameFormat = "first_last" | "last_first";
export type StudentNameSort =
  | "first_last_asc"
  | "first_last_desc"
  | "last_first_asc"
  | "last_first_desc";

export const DEFAULT_STUDENT_NAME_SORT: StudentNameSort = "first_last_asc";

const LEGACY_STUDENT_NAME_SORTS: Record<string, StudentNameSort> = {
  name_asc: "first_last_asc",
  name_desc: "first_last_desc",
};

export function parseStudentNameSort(value: string | null | undefined): StudentNameSort {
  if (
    value === "first_last_asc" ||
    value === "first_last_desc" ||
    value === "last_first_asc" ||
    value === "last_first_desc"
  ) {
    return value;
  }
  return (value && LEGACY_STUDENT_NAME_SORTS[value]) || DEFAULT_STUDENT_NAME_SORT;
}

export function studentNameSortFormat(sort: StudentNameSort): StudentNameFormat {
  return sort.startsWith("last_first") ? "last_first" : "first_last";
}

export function studentNameSortDescending(sort: StudentNameSort): boolean {
  return sort.endsWith("_desc");
}

export function studentNameSortValue(
  format: StudentNameFormat,
  descending: boolean,
): StudentNameSort {
  return `${format}_${descending ? "desc" : "asc"}` as StudentNameSort;
}

export function toggleStudentNameSortDirection(sort: StudentNameSort): StudentNameSort {
  return studentNameSortValue(studentNameSortFormat(sort), !studentNameSortDescending(sort));
}

export function withStudentNameSortFormat(
  sort: StudentNameSort,
  format: StudentNameFormat,
): StudentNameSort {
  return studentNameSortValue(format, studentNameSortDescending(sort));
}

function cleanName(value: string): string {
  return value.replace(/\s+/g, " ").trim();
}

/**
 * Best-effort split of one provider display name into given/family portions.
 * This is an ordering/display heuristic only: multiword family names, suffixes,
 * mononyms, group labels, and anonymous identifiers cannot be represented
 * perfectly by the single display-name field. Comma-written names are read
 * as "family, given" for both ordering modes.
 */
export function splitStudentDisplayName(name: string): { given: string; family: string } {
  const cleaned = cleanName(name);
  if (!cleaned) return { given: "", family: "" };

  const comma = cleaned.indexOf(",");
  if (comma >= 0) {
    const family = cleanName(cleaned.slice(0, comma));
    const given = cleanName(cleaned.slice(comma + 1).replace(/,/g, " "));
    if (family && given) return { given, family };
  }

  const parts = cleaned.split(" ");
  if (parts.length === 1) return { given: cleaned, family: "" };
  return { given: parts.slice(0, -1).join(" "), family: parts[parts.length - 1] };
}

export function studentNameOrderingValue(name: string, format: StudentNameFormat): string {
  const { given, family } = splitStudentDisplayName(name);
  if (!family) return given;
  return format === "last_first" ? `${family}, ${given}` : `${given} ${family}`;
}

const NON_PERSON_LABEL_RE = /^(?:Group \d+|Learner #\d+|[A-Z0-9]{4} [A-Z0-9]{4})$/;

/** Visible table label for the selected format, leaving machine-generated labels intact. */
export function studentNameDisplayValue(
  name: string,
  format: StudentNameFormat,
  treatAsPersonName = true,
): string {
  if (
    format === "first_last" ||
    !treatAsPersonName ||
    NON_PERSON_LABEL_RE.test(cleanName(name))
  ) {
    return name;
  }
  return studentNameOrderingValue(name, "last_first");
}

function compareText(a: string, b: string): number {
  if (a === b) return 0;
  return a < b ? -1 : 1;
}

/** Compare two visible labels in one of the four student-name orderings. */
export function compareStudentNames(a: string, b: string, sort: StudentNameSort): number {
  const format = studentNameSortFormat(sort);
  const aOrdering = studentNameOrderingValue(a, format).toLowerCase();
  const bOrdering = studentNameOrderingValue(b, format).toLowerCase();
  const diff =
    compareText(aOrdering, bOrdering) ||
    compareText(cleanName(a).toLowerCase(), cleanName(b).toLowerCase()) ||
    compareText(a, b);
  return studentNameSortDescending(sort) ? -diff : diff;
}

export function studentNameFormatLabel(format: StudentNameFormat): string {
  return format === "last_first" ? "last, first" : "first last";
}

export function studentNameDirectionLabel(sort: StudentNameSort): string {
  return studentNameSortDescending(sort) ? "Z–A" : "A–Z";
}
