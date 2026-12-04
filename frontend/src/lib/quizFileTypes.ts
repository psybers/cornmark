/**
 * Canonical file-type tokens for quiz ``file_upload`` questions
 * (mirrors ``FILE_UPLOAD_TYPE_CATALOG`` in ``apps.quizzes.services``,
 * ADR 0111). ``jpeg`` covers both ``.jpg`` and ``.jpeg`` files.
 * Instructors narrow the set per question; the backend enforces it.
 */

export interface QuizFileType {
  token: string;
  label: string;
  /** Value for the file input's ``accept`` attribute. */
  accept: string;
}

export const QUIZ_FILE_TYPES: QuizFileType[] = [
  { token: "pdf", label: "PDF (.pdf)", accept: ".pdf" },
  { token: "png", label: "PNG image (.png)", accept: ".png" },
  { token: "jpeg", label: "JPEG image (.jpg, .jpeg)", accept: ".jpg,.jpeg" },
  { token: "gif", label: "GIF image (.gif)", accept: ".gif" },
  { token: "webp", label: "WebP image (.webp)", accept: ".webp" },
  { token: "csv", label: "CSV (.csv)", accept: ".csv" },
  { token: "txt", label: "Text (.txt)", accept: ".txt" },
  { token: "md", label: "Markdown (.md)", accept: ".md" },
  { token: "docx", label: "Word (.docx)", accept: ".docx" },
  { token: "xlsx", label: "Excel (.xlsx)", accept: ".xlsx" },
  { token: "pptx", label: "PowerPoint (.pptx)", accept: ".pptx" },
];

export const ALL_QUIZ_FILE_TYPE_TOKENS: string[] = QUIZ_FILE_TYPES.map((t) => t.token);

const BY_TOKEN = new Map(QUIZ_FILE_TYPES.map((t) => [t.token, t]));

/** ``accept`` attribute value for a question's allowed types (null = all). */
export function fileTypeAccept(allowed: string[] | null | undefined): string {
  const tokens = allowed && allowed.length > 0 ? allowed : ALL_QUIZ_FILE_TYPE_TOKENS;
  return QUIZ_FILE_TYPES.filter((t) => tokens.includes(t.token))
    .map((t) => t.accept)
    .join(",");
}

/** Short human label for the allowed set, e.g. "PDF, PNG" or "All supported types". */
export function fileTypeSummary(allowed: string[] | null | undefined): string {
  if (!allowed || allowed.length === 0 || allowed.length === ALL_QUIZ_FILE_TYPE_TOKENS.length) {
    return "All supported types";
  }
  return allowed.map((t) => BY_TOKEN.get(t)?.label ?? t).join(", ");
}

/** Extension-based client hint; the server performs the authoritative check. */
export function fileMatchesAllowedTypes(
  file: File,
  allowed: string[] | null | undefined,
): boolean {
  if (!allowed || allowed.length === 0) return true;
  const name = file.name.toLowerCase();
  const dot = name.lastIndexOf(".");
  if (dot < 0) return true; // no extension — let the server inspect content type
  let ext = name.slice(dot + 1);
  if (ext === "jpg") ext = "jpeg";
  return allowed.includes(ext);
}
