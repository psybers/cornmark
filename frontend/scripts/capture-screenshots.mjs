#!/usr/bin/env node
/**
 * Regenerate the bundled UI screenshots used by the help articles and the
 * signed-out landing page.
 *
 * Reads `src/help/screenshot-manifest.json` — a human-editable list of
 * shots (page, demo user, setup actions, output file). For each shot it
 * logs in as the configured demo user (once per user), resolves course /
 * assignment / grading-version / question / code-project / attempt /
 * quiz / pdf-assignment / learner-course / learner-exam / learner-project /
 * learner-quiz / learner-pdf IDs through the live API
 * so the manifest never hardcodes database IDs,
 * performs any declared actions, waits for the page to settle, and writes
 * a PNG under `outputDir` (`src/help/images/`). Help articles reference
 * the files as `![alt](images/<file>.png)`; `HelpMarkdown` bundles them,
 * and the landing page reuses the same `HELP_IMAGES` map.
 *
 * Prerequisites (same as the live e2e specs):
 *   cd backend && DJANGO_DEBUG=1 CORNMARK_DEMO_MODE=1 uv run python manage.py reset_demo
 *   cd backend && DJANGO_DEBUG=1 uv run python manage.py runserver
 * The Vite dev server is started automatically if nothing is listening on
 * `baseURL`. Do NOT run this against a database you cannot reset — shots
 * are read-only, but the pages they capture reflect whatever is seeded.
 *
 * Usage (from frontend/):
 *   pnpm screenshots                    # capture every shot
 *   pnpm screenshots -- --filter verify # only matching shot ids
 *   pnpm screenshots -- --list          # print the manifest, capture nothing
 */

import { spawn } from "node:child_process";
import { mkdirSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const FRONTEND_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const MANIFEST_PATH = join(FRONTEND_ROOT, "src/help/screenshot-manifest.json");

const args = process.argv.slice(2);
const filterIndex = args.indexOf("--filter");
if (filterIndex !== -1 && !args[filterIndex + 1]) {
  console.error("--filter requires a value (a substring of the shot id).");
  process.exit(1);
}
const filterArg = filterIndex === -1 ? null : args[filterIndex + 1];
const listOnly = args.includes("--list");

const manifest = JSON.parse(readFileSync(MANIFEST_PATH, "utf8"));
const shots = manifest.shots.filter(
  (shot) => !filterArg || shot.id.includes(filterArg),
);

if (listOnly) {
  for (const shot of shots) {
    console.log(
      `${shot.id.padEnd(22)} ${String(shot.login ?? "-").padEnd(11)} ${shot.url}`,
    );
  }
  process.exit(0);
}

const { chromium } = await import("@playwright/test");

const baseURL =
  process.env.CORNMARK_SCREENSHOT_BASE_URL ??
  manifest.baseURL ??
  "http://localhost:5173";
const outputDir = resolve(FRONTEND_ROOT, manifest.outputDir ?? "src/help/images");
mkdirSync(outputDir, { recursive: true });

// ---------------------------------------------------------------- server --

async function serverUp(url) {
  try {
    const res = await fetch(url, { signal: AbortSignal.timeout(2000) });
    return res.status < 500;
  } catch {
    return false;
  }
}

let devServer = null;
function killDevServer() {
  if (!devServer) return;
  // detached: true puts pnpm (and its vite child) in their own process
  // group so the whole tree dies together on every exit path.
  try {
    process.kill(-devServer.pid, "SIGTERM");
  } catch {
    devServer.kill("SIGTERM");
  }
  devServer = null;
}
process.on("exit", killDevServer);
for (const sig of ["SIGINT", "SIGTERM"]) {
  process.on(sig, () => process.exit(130));
}

if (!(await serverUp(baseURL))) {
  console.log(`Dev server not reachable at ${baseURL}; starting \`pnpm dev\`...`);
  devServer = spawn(
    "pnpm",
    ["dev", "--port", new URL(baseURL).port || "5173", "--strictPort"],
    { cwd: FRONTEND_ROOT, stdio: "ignore", detached: true },
  );
  const deadline = Date.now() + 60_000;
  while (!(await serverUp(baseURL))) {
    if (Date.now() > deadline) {
      console.error("Timed out waiting for the Vite dev server.");
      killDevServer();
      process.exit(1);
    }
    await new Promise((r) => setTimeout(r, 500));
  }
}

// ----------------------------------------------------------------- helpers --

async function apiGetAll(page, url) {
  const results = [];
  let next = url;
  while (next) {
    const res = await page.request.get(next);
    if (!res.ok()) throw new Error(`GET ${next} -> ${res.status()}`);
    const body = await res.json();
    // List endpoints return either a paginated `{results, next}` envelope
    // or a plain array (e.g. the code-projects list).
    results.push(...(Array.isArray(body) ? body : (body.results ?? [body])));
    next = Array.isArray(body) ? null : (body.next ?? null);
  }
  return results;
}

function pickByName(items, nameContains, label, field = "name") {
  const candidates = Array.isArray(nameContains) ? nameContains : [nameContains];
  for (const needle of candidates) {
    const found = items.find((item) =>
      String(item[field] ?? "")
        .toLowerCase()
        .includes(String(needle).toLowerCase()),
    );
    if (found) return found;
  }
  throw new Error(
    `Could not resolve ${label}: none of ${JSON.stringify(candidates)} matched ` +
      `(${items.map((i) => i[field]).join(", ") || "no items"})`,
  );
}

/** Resolve `{course.id}` / `{assignment.id}` / `{version.id}` / `{question.id}`
 * / `{project.id}` / `{attempt.id}`. */
async function resolveShot(page, shot) {
  const vars = {};
  const spec = shot.resolve ?? {};

  if (
    spec.course ||
    spec.assignment ||
    spec.project ||
    spec.attempt ||
    spec.quiz ||
    spec.pdf
  ) {
    const courses = await apiGetAll(page, "/api/v1/courses/");
    if (spec.course) {
      vars.course = pickByName(courses, spec.course.nameContains, "course");
    }
    const course = vars.course;
    if (!course) {
      throw new Error(
        `Shot "${shot.id}" resolves course-scoped IDs but declares no course`,
      );
    }
    if (spec.assignment) {
      const assignments = await apiGetAll(
        page,
        `/api/v1/courses/${course.id}/assignments/`,
      );
      vars.assignment = pickByName(assignments, spec.assignment.nameContains, "assignment");
    }
    if (spec.project) {
      const projects = await apiGetAll(
        page,
        `/api/v1/courses/${course.id}/code-projects/`,
      );
      // List rows carry the linked assignment's name, not a project name.
      vars.project = pickByName(
        projects,
        spec.project.nameContains,
        "code project",
        spec.project.field ?? "assignment_name",
      );
    }
    if (spec.quiz) {
      const quizzes = await apiGetAll(page, `/api/v1/courses/${course.id}/quizzes/`);
      // List rows carry the linked assignment's name, not a quiz title.
      vars.quiz = pickByName(
        quizzes,
        spec.quiz.nameContains,
        "quiz",
        spec.quiz.field ?? "assignment_name",
      );
    }
    if (spec.pdf) {
      const pdfs = await apiGetAll(
        page,
        `/api/v1/courses/${course.id}/pdf-assignments/`,
      );
      vars.pdf = pickByName(
        pdfs,
        spec.pdf.nameContains,
        "pdf assignment",
        spec.pdf.field ?? "assignment_name",
      );
    }
    if (spec.attempt) {
      if (!vars.project) {
        throw new Error(
          `Shot "${shot.id}" resolves attempt but has no project`,
        );
      }
      const attempts = await apiGetAll(
        page,
        `/api/v1/courses/${course.id}/code-projects/${vars.project.id}/attempts/`,
      );
      const aSpec = spec.attempt;
      const needles = aSpec.studentNameContains
        ? Array.isArray(aSpec.studentNameContains)
          ? aSpec.studentNameContains
          : [aSpec.studentNameContains]
        : [null];
      let attempt = null;
      for (const needle of needles) {
        attempt = needle
          ? attempts.find((a) =>
              String(a.student_name ?? "")
                .toLowerCase()
                .includes(String(needle).toLowerCase()),
            )
          : attempts[0];
        if (attempt) break;
      }
      if (!attempt) {
        throw new Error(
          attempts.length === 0
            ? `Could not resolve code-project attempt for "${shot.id}": no attempts`
            : `Could not resolve code-project attempt for "${shot.id}": ` +
                `${attempts.length} attempt(s), none matched ${JSON.stringify(aSpec.studentNameContains)}`,
        );
      }
      vars.attempt = attempt;
    }
    if (spec.version || spec.question) {
      if (!vars.assignment) {
        throw new Error(
          `Shot "${shot.id}" resolves version/question but has no assignment`,
        );
      }
      const base = `/api/v1/courses/${course.id}/assignments/${vars.assignment.id}`;
      if (spec.version) {
        const res = await page.request.get(`${base}/grading/queue/`);
        if (!res.ok()) throw new Error(`GET grading queue -> ${res.status()}`);
        const body = await res.json();
        const versions = body.versions ?? body.results ?? [];
        const vSpec = spec.version;
        const needles = vSpec.queueStudentNameContains
          ? Array.isArray(vSpec.queueStudentNameContains)
            ? vSpec.queueStudentNameContains
            : [vSpec.queueStudentNameContains]
          : [null];
        let version = null;
        for (const needle of needles) {
          version = needle
            ? versions.find((v) =>
                String(v.student_name ?? "")
                  .toLowerCase()
                  .includes(String(needle).toLowerCase()),
              )
            : versions[0];
          if (version) break;
        }
        if (!version) {
          throw new Error(
            `Could not resolve grading version for "${shot.id}": no queue entries`,
          );
        }
        // Queue entries key the submission version as `version_id`.
        vars.version = { ...version, id: version.version_id ?? version.id };
      }
      if (spec.question) {
        const res = await page.request.get(`${base}/outline/`);
        if (!res.ok()) throw new Error(`GET outline -> ${res.status()}`);
        const body = await res.json();
        const questions = body.questions ?? body.results ?? [];
        const leaves = questions.filter((q) => (q.descendant_count ?? 0) === 0);
        const qSpec = spec.question;
        const found = qSpec.titleContains
          ? leaves.find((q) =>
              String(q.title ?? "")
                .toLowerCase()
                .includes(String(qSpec.titleContains).toLowerCase()),
            )
          : leaves[0];
        if (!found) throw new Error(`Could not resolve leaf question for "${shot.id}"`);
        vars.question = found;
      }
    }
  } else if (spec.version || spec.question) {
    throw new Error(`Shot "${shot.id}" resolves version/question without a course`);
  }
  // spec.project/attempt without spec.course is already rejected above:
  // they imply the first branch, which requires a resolved course.

  // Learner scope: /api/v1/learner/* endpoints keyed by the learner login's
  // approved enrollments rather than staff course membership.
  if (spec.learnerCourse) {
    const enrollments = await apiGetAll(page, "/api/v1/learner/enrollments/");
    vars.learnerCourse = pickByName(
      enrollments.map((e) => ({ id: e.course_id, name: e.course_name })),
      spec.learnerCourse.nameContains,
      "learner course",
    );
  }
  if (
    spec.learnerExam ||
    spec.learnerProject ||
    spec.learnerQuiz ||
    spec.learnerPdf
  ) {
    const cid = vars.learnerCourse?.id;
    if (cid === undefined) {
      throw new Error(
        `Shot "${shot.id}" resolves learnerExam/learnerProject/learnerQuiz/learnerPdf but has no learnerCourse`,
      );
    }
    if (spec.learnerQuiz) {
      const res = await page.request.get(
        `/api/v1/learner/courses/${cid}/quizzes/`,
      );
      if (!res.ok()) throw new Error(`GET learner quizzes -> ${res.status()}`);
      const body = await res.json();
      vars.learnerQuiz = pickByName(
        body.quizzes ?? [],
        spec.learnerQuiz.nameContains,
        "learner quiz",
        "title",
      );
    }
    if (spec.learnerPdf) {
      const pdfs = await apiGetAll(
        page,
        `/api/v1/learner/courses/${cid}/assignments/`,
      );
      vars.learnerPdf = pickByName(
        pdfs,
        spec.learnerPdf.nameContains,
        "learner pdf assignment",
        "name",
      );
    }
    if (spec.learnerExam) {
      const exams = await apiGetAll(
        page,
        `/api/v1/learner/courses/${cid}/exams/`,
      );
      vars.learnerExam = pickByName(exams, spec.learnerExam.nameContains, "learner exam");
    }
    if (spec.learnerProject) {
      const projects = await apiGetAll(
        page,
        `/api/v1/learner/courses/${cid}/code-projects/`,
      );
      vars.learnerProject = pickByName(
        projects.map((p) => ({ id: p.id, name: p.assignment_name })),
        spec.learnerProject.nameContains,
        "learner project",
      );
    }
  }
  return vars;
}

function renderUrl(template, vars) {
  return template.replace(/\{(\w+)\.(\w+)\}/g, (_m, kind, field) => {
    const value = vars[kind]?.[field];
    if (value === undefined) throw new Error(`Unresolved URL token {${kind}.${field}}`);
    return String(value);
  });
}

// ------------------------------------------------------------------ actions --

async function runAction(page, action) {
  const [kind, value] = Object.entries(action)[0];
  switch (kind) {
    case "click":
      await page.locator(value).first().click();
      break;
    case "clickText":
      await page.getByText(value).first().click();
      break;
    case "clickRole":
      await page.getByRole(value.role, { name: value.name }).first().click();
      break;
    case "fillLabel":
      await page.getByLabel(value.label).fill(String(value.value));
      break;
    case "fill":
      await page.locator(value.selector).first().fill(String(value.value));
      break;
    case "selectOption":
      await page.getByLabel(value.label).selectOption(String(value.value));
      break;
    case "press":
      await page.keyboard.press(value);
      break;
    case "goto":
      await page.goto(value);
      break;
    case "waitForText":
      await page.getByText(value).first().waitFor({ state: "visible", timeout: 20_000 });
      break;
    case "waitForSelector":
      await page.locator(value).first().waitFor({ state: "visible", timeout: 20_000 });
      break;
    case "waitForTimeout":
      await page.waitForTimeout(Number(value));
      break;
    default:
      throw new Error(`Unknown action "${kind}"`);
  }
}

async function waitForShot(page, waitFor) {
  if (!waitFor) return;
  if (typeof waitFor === "string") {
    await page.getByText(waitFor).first().waitFor({ state: "visible", timeout: 20_000 });
    return;
  }
  if (waitFor.text) {
    await page.getByText(waitFor.text).first().waitFor({ state: "visible", timeout: 20_000 });
  }
  if (waitFor.selector) {
    await page.locator(waitFor.selector).first().waitFor({ state: "visible", timeout: 20_000 });
  }
}

// -------------------------------------------------------------------- login --

async function login(page, user) {
  for (let attempt = 0; attempt < 2; attempt += 1) {
    await page.goto("/login");
    await page.getByLabel("Email address").fill(user.email);
    await page.getByLabel("Password").fill(user.password);
    await page.getByRole("button", { name: "Log in" }).click();
    try {
      await page.waitForURL(`${baseURL}/`, { timeout: 5_000 });
      return;
    } catch {
      if (attempt === 1) throw new Error(`Login failed for ${user.email} (throttled?)`);
      await page.waitForTimeout(65_000);
    }
  }
}

// --------------------------------------------------------------------- main --

const browser = await chromium.launch();
const contexts = new Map(); // login key -> { context, page }
const failures = [];

async function contextFor(shot) {
  const key = shot.login ?? "anonymous";
  if (contexts.has(key)) return contexts.get(key);
  const context = await browser.newContext({
    baseURL,
    viewport: {
      width: manifest.viewport?.width ?? 1440,
      height: manifest.viewport?.height ?? 900,
    },
    deviceScaleFactor: manifest.viewport?.deviceScaleFactor ?? 1,
  });
  const page = await context.newPage();
  if (shot.login) {
    const user = manifest.users?.[shot.login];
    if (!user) throw new Error(`Shot "${shot.id}" references unknown user "${shot.login}"`);
    await login(page, user);
  }
  contexts.set(key, { context, page });
  return contexts.get(key);
}

for (const shot of shots) {
  try {
    const { page } = await contextFor(shot);
    const vars = await resolveShot(page, shot);
    const url = renderUrl(shot.url, vars);
    await page.goto(url);
    for (const action of shot.actions ?? []) {
      await runAction(page, action);
    }
    await waitForShot(page, shot.waitFor);
    // Let images/fonts settle so the PNG is not mid-render.
    await page.waitForLoadState("networkidle", { timeout: 15_000 }).catch(() => {});
    const outPath = join(outputDir, shot.file);
    if (shot.element) {
      await page.locator(shot.element).first().screenshot({ path: outPath });
    } else {
      await page.screenshot({ path: outPath, fullPage: Boolean(shot.fullPage) });
    }
    console.log(`ok    ${shot.id} -> ${shot.file}`);
  } catch (error) {
    if (shot.optional) {
      // Data-dependent shots (e.g. grading queue entries) may not exist in
      // every seeded dataset; warn instead of failing the whole run.
      console.warn(`SKIP  ${shot.id}: ${error.message}`);
      continue;
    }
    failures.push(shot.id);
    console.error(`FAIL  ${shot.id}: ${error.message}`);
  }
}

for (const { context } of contexts.values()) await context.close();
await browser.close();
killDevServer();

if (failures.length) {
  console.error(`\n${failures.length} shot(s) failed: ${failures.join(", ")}`);
  process.exit(1);
}
console.log(`\nWrote ${shots.length} screenshot(s) to ${outputDir}`);
