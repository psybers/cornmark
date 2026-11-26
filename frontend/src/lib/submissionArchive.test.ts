import { unzipSync } from "fflate";
import { describe, expect, it } from "vitest";

import { buildSubmissionArchive } from "./submissionArchive";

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
});
