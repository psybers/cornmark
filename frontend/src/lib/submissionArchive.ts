import { zipSync } from "fflate";

export interface SubmissionArchiveEntry {
  file: File;
  path: string;
  /** True when a safe browser-provided directory path was preserved. */
  hasRelativePath: boolean;
  /** True when this path was renamed to avoid overwriting a duplicate. */
  renamedForDuplicate: boolean;
}

function safeBasename(rawName: string): string {
  // eslint-disable-next-line no-control-regex -- strip controls from untrusted file names
  const name = rawName.replaceAll("\\", "/").split("/").pop()?.replace(/[\x00-\x1f]/g, "").trim();
  return name && name !== "." && name !== ".." ? name : "file";
}

function safeBrowserPath(file: File): string | null {
  const rawPath = file.webkitRelativePath;
  if (!rawPath) return null;
  // Directory-selection paths should be relative POSIX paths. Reject the
  // whole browser path on traversal/absolute/Windows syntax and fall back to
  // the safe basename; never "repair" a traversal path into another folder.
  if (
    rawPath.startsWith("/") ||
    rawPath.startsWith("\\") ||
    /^[A-Za-z]:/.test(rawPath) ||
    rawPath.includes("\\") ||
    rawPath.includes("\0") ||
    // eslint-disable-next-line no-control-regex -- unsafe paths are rejected
    /[\x00-\x1f]/.test(rawPath)
  ) {
    return null;
  }
  const parts = rawPath.split("/");
  if (parts.some((part) => part === "" || part === "." || part === "..")) return null;
  // Leading/trailing whitespace in a path segment is legal but surprising in
  // an archive; trimming it would silently rename the learner's files, so
  // fall back to the safe basename instead of repairing the path.
  if (parts.some((part) => part !== part.trim())) return null;
  return parts.join("/");
}

function addSuffix(path: string, suffix: number): string {
  const slash = path.lastIndexOf("/");
  const directory = slash < 0 ? "" : path.slice(0, slash + 1);
  const basename = slash < 0 ? path : path.slice(slash + 1);
  const dot = basename.lastIndexOf(".");
  const stem = dot > 0 ? basename.slice(0, dot) : basename;
  const ext = dot > 0 ? basename.slice(dot) : "";
  return `${directory}${stem} (${suffix})${ext}`;
}

/**
 * Resolve safe archive paths for a learner's selection.
 *
 * The browser's webkitRelativePath is used only when it is a safe relative
 * path. Repeated paths are renamed in their own directory (e.g. `src/main
 * (2).py`) rather than silently overwriting an earlier file.
 */
export function submissionArchiveEntries(files: File[]): SubmissionArchiveEntry[] {
  const used = new Set<string>();
  return files.map((file) => {
    const browserPath = safeBrowserPath(file);
    const basePath = browserPath ?? safeBasename(file.name);
    let path = basePath;
    let index = 2;
    while (used.has(path)) {
      path = addSuffix(basePath, index);
      index += 1;
    }
    used.add(path);
    return {
      file,
      path,
      hasRelativePath: browserPath !== null,
      renamedForDuplicate: path !== basePath,
    };
  });
}

/**
 * Build the ZIP the submissions endpoint expects from a learner's file
 * selection. A lone `.zip` is passed through unchanged; other files are
 * bundled while preserving safe browser directory paths.
 */
export async function buildSubmissionArchive(files: File[]): Promise<File> {
  if (files.length === 1 && files[0].name.toLowerCase().endsWith(".zip")) {
    return files[0];
  }
  const entries: Record<string, Uint8Array> = {};
  for (const entry of submissionArchiveEntries(files)) {
    entries[entry.path] = new Uint8Array(await entry.file.arrayBuffer());
  }
  const zipped = zipSync(entries);
  return new File([zipped], "submission.zip", { type: "application/zip" });
}
