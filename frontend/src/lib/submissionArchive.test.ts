import { unzipSync } from "fflate";
import { describe, expect, it } from "vitest";

import {
  buildSubmissionArchive,
  submissionArchiveEntries,
} from "./submissionArchive";

async function entriesOf(file: File): Promise<Record<string, Uint8Array>> {
  return unzipSync(new Uint8Array(await file.arrayBuffer()));
}

describe("buildSubmissionArchive", () => {
  it("passes a lone zip file through untouched", async () => {
    const zip = new File(["zip-bytes"], "project.zip", { type: "application/zip" });
    const result = await buildSubmissionArchive([zip]);
    expect(result).toBe(zip);
  });

  it("bundles multiple files under their basenames", async () => {
    const result = await buildSubmissionArchive([
      new File(["print(1)\n"], "main.py"),
      new File(["X = 1\n"], "util.py"),
    ]);
    expect(result.name).toBe("submission.zip");
    const entries = await entriesOf(result);
    expect(Object.keys(entries).sort()).toEqual(["main.py", "util.py"]);
    expect(new TextDecoder().decode(entries["main.py"])).toBe("print(1)\n");
  });

  it("zips a single non-zip file", async () => {
    const result = await buildSubmissionArchive([new File(["x=1\n"], "solution.py")]);
    const entries = await entriesOf(result);
    expect(Object.keys(entries)).toEqual(["solution.py"]);
  });

  it("deduplicates colliding basenames", async () => {
    const result = await buildSubmissionArchive([
      new File(["a"], "main.py"),
      new File(["b"], "main.py"),
    ]);
    const entries = await entriesOf(result);
    expect(Object.keys(entries).sort()).toEqual(["main (2).py", "main.py"]);
  });

  it("preserves safe browser-provided directory paths in the ZIP", async () => {
    const main = new File(["print(1)"], "main.py");
    const util = new File(["x = 1"], "util.py");
    Object.defineProperty(main, "webkitRelativePath", {
      value: "project/src/main.py",
    });
    Object.defineProperty(util, "webkitRelativePath", {
      value: "project/lib/util.py",
    });
    const result = await buildSubmissionArchive([main, util]);
    const entries = await entriesOf(result);

    expect(Object.keys(entries).sort()).toEqual([
      "project/lib/util.py",
      "project/src/main.py",
    ]);
  });

  it.each([
    "../escape.py",
    "/absolute/main.py",
    "C:/absolute.py",
    "src/../../escape.py",
    " padded/main.py",
    "src/main.py ",
  ])("falls back to a safe basename for unsafe relative paths (%s)", (path) => {
    const file = new File(["x = 1"], "main.py");
    Object.defineProperty(file, "webkitRelativePath", { value: path });

    expect(submissionArchiveEntries([file])).toEqual([
      {
        file,
        path: "main.py",
        hasRelativePath: false,
        renamedForDuplicate: false,
      },
    ]);
  });

  it("preserves identical basenames in separate folders and renames exact duplicate paths", () => {
    const makeFile = (name: string, path: string) => {
      const file = new File(["x"], name);
      Object.defineProperty(file, "webkitRelativePath", { value: path });
      return file;
    };
    const entries = submissionArchiveEntries([
      makeFile("main.py", "one/main.py"),
      makeFile("main.py", "two/main.py"),
      makeFile("main.py", "one/main.py"),
    ]);

    expect(entries.map(({ path, renamedForDuplicate }) => [path, renamedForDuplicate])).toEqual([
      ["one/main.py", false],
      ["two/main.py", false],
      ["one/main (2).py", true],
    ]);
  });
});
