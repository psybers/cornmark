import { zipSync } from "fflate";

function uniqueEntryName(rawName: string, used: Set<string>): string {
  // eslint-disable-next-line no-control-regex -- strip control chars the backend rejects
  let name = (rawName.split(/[\\/]/).pop() ?? "").replace(/[\x00-\x1f]/g, "").trim();
  if (name === "" || name === "." || name === "..") name = "file";
  if (!used.has(name)) {
    used.add(name);
    return name;
  }
  const dot = name.lastIndexOf(".");
  const stem = dot > 0 ? name.slice(0, dot) : name;
  const ext = dot > 0 ? name.slice(dot) : "";
  let index = 2;
  let candidate = `${stem} (${index})${ext}`;
  while (used.has(candidate)) {
    index += 1;
    candidate = `${stem} (${index})${ext}`;
  }
  used.add(candidate);
  return candidate;
}

/**
 * Build the ZIP the submissions endpoint expects from a learner's file
 * selection. A lone ``.zip`` is passed through untouched; anything else
 * (multiple files, or a single non-zip file) is bundled client-side with
 * each file's basename as its archive member name.
 */
export async function buildSubmissionArchive(files: File[]): Promise<File> {
  if (files.length === 1 && files[0].name.toLowerCase().endsWith(".zip")) {
    return files[0];
  }
  const used = new Set<string>();
  const entries: Record<string, Uint8Array> = {};
  for (const file of files) {
    entries[uniqueEntryName(file.name, used)] = new Uint8Array(await file.arrayBuffer());
  }
  const zipped = zipSync(entries);
  return new File([zipped], "submission.zip", { type: "application/zip" });
}
