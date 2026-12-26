import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { QuizQuestionEditor } from "./QuizQuestionEditor";
import type { Quiz } from "../api/client";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const QUIZ: Quiz = {
  id: 7,
  assignment_id: 5,
  assignment_name: "Chapter 3 quiz",
  external_assignment_id: "ext-5",
  points_possible: "10.00",
  lms_linked: true,
  lms_open_at: null,
  lms_due_at: null,
  open_at: null,
  due_at: null,
  effective_open_at: null,
  effective_due_at: null,
  description: "",
  time_limit_minutes: null,
  paginate_by_group: false,
  shuffle_questions: false,
  regrade_request_window_days: null,
  regrade_request_window_unlimited: false,
  allow_late_submissions: false,
  late_cutoff_at: null,
  late_penalty: { preset: "none" },
  late_acceptance_deadline: null,
  state: "draft",
  revision: 3,
  export: { released: false, results_revision: 0, destination: null },
  can_delete: true,
};

const LEAF = {
  id: 11,
  parent_id: null,
  position: 0,
  depth: 0,
  title: "Define osmosis",
  body: "In your own words.",
  kind: "leaf",
  question_type: "short_answer",
  selection_mode: null,
  points: "10.00",
  expected: { accepted: ["diffusion of water"], strip_spaces: true, lowercase: true, regex_enabled: false },
  options: [],
  match_items: [],
};

const GROUP = {
  id: 12,
  parent_id: null,
  position: 1,
  depth: 0,
  title: "Section B",
  body: "",
  kind: "group",
  question_type: null,
  selection_mode: null,
  points: null,
  expected: null,
  options: [],
  match_items: [],
};

const CHILD = {
  ...LEAF,
  id: 13,
  parent_id: 12,
  position: 0,
  depth: 1,
  title: "Child question",
  points: "5.00",
};

function doc(questions: unknown[] = [LEAF, GROUP, CHILD], revision = 3) {
  return { questions, revision };
}

function stubFetch(handlers: Record<string, (init?: RequestInit) => Response> = {}) {
  const requests: { url: string; method: string; body: unknown }[] = [];
  const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const parsed =
      init?.body && typeof init.body === "string" ? JSON.parse(init.body) : undefined;
    requests.push({ url, method, body: parsed });
    if (url === "/api/v1/auth/csrf/") {
      return Promise.resolve(jsonResponse({ csrf_token: "test-token" }));
    }
    for (const [pattern, fn] of Object.entries(handlers)) {
      if (url === pattern || url.startsWith(pattern)) {
        return Promise.resolve(fn(init));
      }
    }
    if (url === "/api/v1/courses/1/quizzes/7/questions/" && method === "GET") {
      return Promise.resolve(jsonResponse(doc()));
    }
    return Promise.resolve(jsonResponse({ code: "nf", detail: "nf", request_id: "" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return requests;
}

function renderEditor(quiz: Quiz = QUIZ) {
  return render(<QuizQuestionEditor courseId="1" quiz={quiz} />);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("QuizQuestionEditor", () => {
  it("renders the question tree with points total", async () => {
    stubFetch();
    renderEditor();
    expect(screen.getByText("Loading questions…").tagName).toBe("P");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(await screen.findByText("Define osmosis")).toBeInTheDocument();
    expect(screen.getByText("Section B")).toBeInTheDocument();
    expect(screen.getByText("Child question")).toBeInTheDocument();
    expect(screen.getByText(/Leaf total/)).toHaveTextContent("Leaf total 15.00 pts / maximum 10.00 pts");
    expect(screen.getByText(/totals differ/)).toBeInTheDocument();
  });

  it("sums fractional leaf points exactly", async () => {
    stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/": () =>
        jsonResponse(doc([
          { ...LEAF, points: "0.10" },
          { ...LEAF, id: 14, title: "Second fraction", points: "0.20" },
        ])),
    });
    renderEditor();
    expect(await screen.findByText(/Leaf total/)).toHaveTextContent("Leaf total 0.30 pts / maximum 10.00 pts");
  });

  it("adds a leaf question with the current revision", async () => {
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/": (init) =>
        init?.method === "POST"
          ? jsonResponse(
              doc([LEAF, GROUP, CHILD, { ...LEAF, id: 20, title: "New question" }], 4),
              201,
            )
          : jsonResponse(doc()),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "+ Question" }));
    await waitFor(() => {
      const post = requests.find(
        (r) => r.url === "/api/v1/courses/1/quizzes/7/questions/" && r.method === "POST",
      );
      expect(post?.body).toMatchObject({
        title: "New question",
        question_type: "short_answer",
        points: "1.00",
        expected_revision: 3,
      });
    });
  });

  it("edits a leaf's expected-answer config and PATCHes the full payload", async () => {
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc(), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    const body = screen.getByRole("textbox", { name: "Question (Markdown)" });
    expect(body).toHaveAttribute(
      "aria-describedby",
      "quiz-question-body-markdown-hint",
    );
    expect(screen.getByRole("button", { name: "1. — Numbered list" })).toBeInTheDocument();
    const accepted = await screen.findByLabelText("Accepted answers");
    expect(accepted).toHaveValue("diffusion of water");
    fireEvent.change(accepted, { target: { value: "diffusion of water\nosmosis" } });
    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/quizzes/7/questions/11/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({
        expected_revision: 3,
        expected: {
          accepted: ["diffusion of water", "osmosis"],
          strip_spaces: true,
          lowercase: true,
          regex_enabled: false,
        },
      });
    });
  });

  it("prompts for alt text when inserting an image and inserts the description (A11Y-15)", async () => {
    stubFetch({
      "/api/v1/courses/1/quizzes/7/images/": () =>
        jsonResponse({ id: 1, name: "cell.png", url: "/img/cell.png" }),
    });
    const { container } = renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));

    const fileInput = container.querySelector('input[type="file"]')!;
    const file = new File(["x"], "cell-membrane_diagram.png", { type: "image/png" });
    fireEvent.change(fileInput, { target: { files: [file] } });

    // The author is asked for a description, prefilled with the cleaned
    // filename stem as a starting draft, with guidance alongside.
    const altInput = await screen.findByRole("textbox", { name: /^Image description/ });
    expect(altInput).toHaveValue("cell membrane diagram");
    expect(screen.getByText(/not a meaningful description/)).toBeInTheDocument();

    fireEvent.change(altInput, { target: { value: "Diagram of a cell membrane" } });
    fireEvent.click(screen.getByRole("button", { name: "Insert" }));
    await waitFor(() => {
      const body = screen.getByRole("textbox", { name: "Question (Markdown)" }) as HTMLTextAreaElement;
      expect(body.value).toContain("![Diagram of a cell membrane](/img/cell.png)");
    });
  });

  it("cancelling the image description prompt inserts nothing", async () => {
    stubFetch();
    const { container } = renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));

    const fileInput = container.querySelector('input[type="file"]')!;
    fireEvent.change(fileInput, {
      target: { files: [new File(["x"], "IMG_1234.png", { type: "image/png" })] },
    });
    expect(await screen.findByRole("textbox", { name: /^Image description/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel insert" }));
    expect(screen.queryByRole("textbox", { name: /^Image description/ })).not.toBeInTheDocument();
    const body = screen.getByRole("textbox", { name: "Question (Markdown)" }) as HTMLTextAreaElement;
    expect(body.value).not.toContain("![");
  });

  it("labels group Markdown notes with their visible context", async () => {
    stubFetch();
    renderEditor();
    await screen.findByText("Section B");
    fireEvent.click(screen.getByRole("button", { name: "Edit Section B" }));

    expect(
      screen.getByRole("textbox", { name: "Group notes (Markdown)" }),
    ).toHaveAttribute("aria-describedby", "quiz-question-body-markdown-hint");
  });

  it("sends regex_enabled and pattern lines for short answers", async () => {
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc(), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    fireEvent.click(await screen.findByLabelText("Enable regular expressions"));
    const patterns = screen.getByLabelText("Answer patterns");
    expect(patterns).toHaveValue("diffusion of water");
    fireEvent.change(patterns, { target: { value: "foo\n^bar$\nbaz|qux" } });
    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/quizzes/7/questions/11/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({
        expected: {
          accepted: ["foo", "^bar$", "baz|qux"],
          strip_spaces: true,
          lowercase: true,
          regex_enabled: true,
        },
      });
    });
  });

  it("recovers literal answers when regex mode is toggled off", async () => {
    const regexLeaf = {
      ...LEAF,
      expected: {
        accepted: ["^diffusion\\ of\\ water$", "^(?:a\\+\\+|C\\+\\+)$"],
        strip_spaces: true,
        lowercase: true,
        regex_enabled: true,
      },
    };
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/": () => jsonResponse(doc([regexLeaf]), 200),
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc([regexLeaf]), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    fireEvent.click(await screen.findByLabelText("Enable regular expressions"));
    const accepted = screen.getByLabelText("Accepted answers");
    expect(accepted).toHaveValue("diffusion of water\na++|C++");
    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/quizzes/7/questions/11/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({
        expected: {
          accepted: ["diffusion of water", "a++|C++"],
          regex_enabled: false,
        },
      });
    });
  });

  it("defaults strip-spaces/lowercase on for unconfigured short answers", async () => {
    const manualLeaf = { ...LEAF, expected: null };
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/": () => jsonResponse(doc([manualLeaf]), 200),
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc([manualLeaf]), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    fireEvent.click(await screen.findByLabelText("Auto-grade with accepted answers"));
    const strip = screen.getByLabelText("Strip spaces");
    const lower = screen.getByLabelText("Ignore case");
    expect(strip).toBeChecked();
    expect(lower).toBeChecked();
    fireEvent.click(lower);
    fireEvent.change(screen.getByLabelText("Accepted answers"), {
      target: { value: "osmosis" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/quizzes/7/questions/11/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({
        expected: { strip_spaces: true, lowercase: false },
      });
    });
  });

  it("keeps explicit false normalization flags unchecked", async () => {
    const strictLeaf = {
      ...LEAF,
      expected: { accepted: ["osmosis"], strip_spaces: false, lowercase: false, regex_enabled: false },
    };
    stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/": () => jsonResponse(doc([strictLeaf]), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    expect(await screen.findByLabelText("Strip spaces")).not.toBeChecked();
    expect(screen.getByLabelText("Ignore case")).not.toBeChecked();
  });

  it("switches a leaf to multiple choice and sends options", async () => {
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc(), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    fireEvent.change(await screen.findByLabelText("Question kind"), {
      target: { value: "multiple_choice" },
    });
    fireEvent.click(screen.getByRole("button", { name: "+ Option" }));
    fireEvent.click(screen.getByRole("button", { name: "+ Option" }));
    fireEvent.change(screen.getByLabelText("Option 1 text"), { target: { value: "A" } });
    fireEvent.change(screen.getByLabelText("Option 2 text"), { target: { value: "B" } });
    fireEvent.click(screen.getByLabelText("Option 1 correct"));
    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/quizzes/7/questions/11/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({
        question_type: "multiple_choice",
        selection_mode: "single",
        expected: null,
        options: [
          { text: "A", is_correct: true },
          { text: "B", is_correct: false },
        ],
      });
    });
  });

  it("sends randomize_options for multiple choice only", async () => {
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc(), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    fireEvent.change(await screen.findByLabelText("Question kind"), {
      target: { value: "multiple_choice" },
    });
    fireEvent.click(screen.getByLabelText("Randomize option order"));
    fireEvent.click(screen.getByRole("button", { name: "+ Option" }));
    fireEvent.click(screen.getByRole("button", { name: "+ Option" }));
    fireEvent.change(screen.getByLabelText("Option 1 text"), { target: { value: "A" } });
    fireEvent.change(screen.getByLabelText("Option 2 text"), { target: { value: "B" } });
    fireEvent.click(screen.getByLabelText("Option 1 correct"));
    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/quizzes/7/questions/11/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({
        question_type: "multiple_choice",
        randomize_options: true,
      });
    });
  });

  it("selects multi-answer mode via the radio buttons", async () => {
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc(), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    fireEvent.change(await screen.findByLabelText("Question kind"), {
      target: { value: "multiple_choice" },
    });
    fireEvent.click(screen.getByRole("radio", { name: "Select many" }));
    fireEvent.click(screen.getByRole("button", { name: "+ Option" }));
    fireEvent.click(screen.getByRole("button", { name: "+ Option" }));
    fireEvent.change(screen.getByLabelText("Option 1 text"), { target: { value: "A" } });
    fireEvent.change(screen.getByLabelText("Option 2 text"), { target: { value: "B" } });
    fireEvent.click(screen.getByLabelText("Option 1 correct"));
    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/quizzes/7/questions/11/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({
        question_type: "multiple_choice",
        selection_mode: "multi",
      });
    });
  });

  it("deletes a leaf after inline confirm", async () => {
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc([GROUP, CHILD], 4), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Delete Define osmosis" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete Define osmosis" }));
    await waitFor(() => {
      const del = requests.find(
        (r) => r.url.startsWith("/api/v1/courses/1/quizzes/7/questions/11/") && r.method === "DELETE",
      );
      expect(del?.url).toContain("expected_revision=3");
    });
  });

  it("locks editing when the quiz is published", async () => {
    stubFetch();
    renderEditor({ ...QUIZ, state: "published" });
    await screen.findByText("Define osmosis");
    expect(screen.queryByRole("button", { name: "Publish quiz" })).not.toBeInTheDocument();
    expect(screen.getByText(/use Settings to unpublish/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Edit / })).not.toBeInTheDocument();
  });

  it("lets staff view question settings on a published quiz, read-only", async () => {
    stubFetch();
    renderEditor({ ...QUIZ, state: "published" });
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "View Define osmosis" }));
    const title = await screen.findByLabelText("Question title");
    expect(title).toHaveValue("Define osmosis");
    expect(title).toBeDisabled();
    expect(screen.getByLabelText("Accepted answers")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Save question" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Close" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    await waitFor(() =>
      expect(screen.queryByLabelText("Question title")).not.toBeInTheDocument(),
    );
  });

  it("closes the edit form after a successful save", async () => {
    stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc(), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    fireEvent.click(await screen.findByRole("button", { name: "Save question" }));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Save question" })).not.toBeInTheDocument(),
    );
    expect(screen.getByRole("button", { name: "Edit Define osmosis" })).toBeInTheDocument();
  });

  it("moves a question within its siblings via position PATCH", async () => {
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc(), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Move Define osmosis down" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/quizzes/7/questions/11/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({ position: 1, expected_revision: 3 });
    });
  });

  it("indents a question only under a preceding group", async () => {
    stubFetch();
    const first = renderEditor();
    await screen.findByText("Define osmosis");
    // LEAF has no previous sibling; CHILD is the first child of its group,
    // so neither can indent.
    expect(
      screen.getByRole("button", { name: "Indent Define osmosis under previous sibling" }),
    ).toBeDisabled();
    expect(
      screen.getByRole("button", { name: "Indent Child question under previous sibling" }),
    ).toBeDisabled();
    first.unmount();
    // A leaf following a group at the same level can indent under it.
    const doc2 = doc([
      GROUP,
      { ...LEAF, id: 14, title: "After group", position: 1 },
    ]);
    const requests2 = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/": () => jsonResponse(doc2, 200),
    });
    renderEditor();
    await screen.findByText("After group");
    const indentBtn = screen.getByRole("button", {
      name: "Indent After group under previous sibling",
    });
    expect(indentBtn).toBeEnabled();
    fireEvent.click(indentBtn);
    await waitFor(() => {
      const patch = requests2.find(
        (r) =>
          r.url === "/api/v1/courses/1/quizzes/7/questions/14/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({ parent_id: 12, expected_revision: 3 });
    });
  });

  it("hides child-creation controls on leaf nodes", async () => {
    stubFetch();
    renderEditor();
    await screen.findByText("Define osmosis");
    expect(
      screen.queryByRole("button", { name: "Add question under Define osmosis" }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Add question under Section B" }),
    ).toBeInTheDocument();
  });

  it("strips is_correct when converting multiple choice to ordering", async () => {
    const mcLeaf = {
      ...LEAF,
      question_type: "multiple_choice",
      selection_mode: "single",
      options: [
        { id: 1, position: 0, text: "A", is_correct: true },
        { id: 2, position: 1, text: "B", is_correct: false },
      ],
    };
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/": () => jsonResponse(doc([mcLeaf]), 200),
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc([mcLeaf]), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    fireEvent.change(await screen.findByLabelText("Question kind"), {
      target: { value: "ordering" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/quizzes/7/questions/11/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({
        question_type: "ordering",
        selection_mode: null,
        expected: null,
        options: [
          { text: "A", is_correct: false },
          { text: "B", is_correct: false },
        ],
      });
    });
  });

  it("edits file-upload allowed types as removable/autocompletable chips", async () => {
    const uploadLeaf = {
      ...LEAF,
      question_type: "file_upload",
      expected: null,
      allowed_file_types: ["pdf", "png"],
    };
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/": () => jsonResponse(doc([uploadLeaf]), 200),
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc([uploadLeaf]), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    expect(await screen.findByText("PDF (.pdf)")).toBeInTheDocument();
    expect(screen.getByText("PNG image (.png)")).toBeInTheDocument();
    // Remove a chip, then autocomplete-add another supported type.
    fireEvent.click(screen.getByRole("button", { name: "Remove PNG image (.png)" }));
    expect(screen.queryByText("PNG image (.png)")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Add file type"), {
      target: { value: "CSV (.csv)" },
    });
    expect(await screen.findByText("CSV (.csv)")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/quizzes/7/questions/11/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({
        question_type: "file_upload",
        allowed_file_types: ["pdf", "csv"],
      });
    });
  });

  it("defaults file-upload allowed types to the full supported set", async () => {
    const uploadLeaf = {
      ...LEAF,
      question_type: "file_upload",
      expected: null,
      allowed_file_types: null,
    };
    stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/": () => jsonResponse(doc([uploadLeaf]), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    expect(await screen.findByText("PDF (.pdf)")).toBeInTheDocument();
    expect(screen.getByText("PowerPoint (.pptx)")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Remove / })).toHaveLength(11);
  });

  it("toggles chip selection and bulk-removes selected types with Delete", async () => {
    const uploadLeaf = {
      ...LEAF,
      question_type: "file_upload",
      expected: null,
      allowed_file_types: ["pdf", "png", "csv"],
    };
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/": () => jsonResponse(doc([uploadLeaf]), 200),
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc([uploadLeaf]), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    expect(await screen.findByText("PDF (.pdf)")).toBeInTheDocument();

    // Select two chips individually, then Delete removes both at once.
    fireEvent.click(screen.getByRole("button", { name: "Select PNG image (.png)" }));
    fireEvent.click(screen.getByRole("button", { name: "Select CSV (.csv)" }));
    expect(
      screen.getByRole("button", { name: "Select PNG image (.png)" }),
    ).toHaveAttribute("aria-pressed", "true");
    fireEvent.keyDown(
      screen.getByRole("button", { name: "Select CSV (.csv)" }),
      { key: "Delete" },
    );
    expect(screen.queryByText("PNG image (.png)")).not.toBeInTheDocument();
    expect(screen.queryByText("CSV (.csv)")).not.toBeInTheDocument();
    expect(screen.getByText("PDF (.pdf)")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/quizzes/7/questions/11/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({ allowed_file_types: ["pdf"] });
    });
  });

  it("select all + Delete empties the list and blocks saving", async () => {
    const uploadLeaf = {
      ...LEAF,
      question_type: "file_upload",
      expected: null,
      allowed_file_types: ["pdf", "png"],
    };
    stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/": () => jsonResponse(doc([uploadLeaf]), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    expect(await screen.findByText("PDF (.pdf)")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Select all" }));
    expect(
      screen.getByRole("button", { name: "Clear selection" }),
    ).toBeInTheDocument();
    // Focus moved into the chips box, so Delete reaches the handler.
    fireEvent.keyDown(document.activeElement as Element, { key: "Delete" });
    expect(
      await screen.findByText("At least one file type is required."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save question" })).toBeDisabled();
  });

  it("selects all chips with Cmd/Ctrl+A, unless the input has text", async () => {
    const uploadLeaf = {
      ...LEAF,
      question_type: "file_upload",
      expected: null,
      allowed_file_types: ["pdf", "png"],
    };
    stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/": () => jsonResponse(doc([uploadLeaf]), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    expect(await screen.findByText("PDF (.pdf)")).toBeInTheDocument();

    const input = screen.getByLabelText("Add file type");
    // Empty input: ⌘A falls through to selecting the chips.
    fireEvent.keyDown(input, { key: "a", metaKey: true });
    expect(
      screen.getByRole("button", { name: "Clear selection" }),
    ).toBeInTheDocument();
    // Toggle back off, then verify a non-empty input keeps native behavior.
    fireEvent.click(screen.getByRole("button", { name: "Clear selection" }));
    fireEvent.change(input, { target: { value: "zzz" } });
    fireEvent.keyDown(input, { key: "a", ctrlKey: true });
    expect(
      screen.getByRole("button", { name: "Select all" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Select PDF (.pdf)" }),
    ).toHaveAttribute("aria-pressed", "false");
  });

  it("Reset restores the full allowed-types list", async () => {
    const uploadLeaf = {
      ...LEAF,
      question_type: "file_upload",
      expected: null,
      allowed_file_types: ["pdf", "png"],
    };
    const requests = stubFetch({
      "/api/v1/courses/1/quizzes/7/questions/": () => jsonResponse(doc([uploadLeaf]), 200),
      "/api/v1/courses/1/quizzes/7/questions/11/": () => jsonResponse(doc([uploadLeaf]), 200),
    });
    renderEditor();
    await screen.findByText("Define osmosis");
    fireEvent.click(screen.getByRole("button", { name: "Edit Define osmosis" }));
    expect(await screen.findByText("PDF (.pdf)")).toBeInTheDocument();
    expect(screen.queryByText("PowerPoint (.pptx)")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Reset" }));
    expect(await screen.findByText("PowerPoint (.pptx)")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /^Remove / })).toHaveLength(11);
    // Full set restored — the Reset link hides itself again.
    expect(screen.queryByRole("button", { name: "Reset" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Save question" }));
    await waitFor(() => {
      const patch = requests.find(
        (r) =>
          r.url === "/api/v1/courses/1/quizzes/7/questions/11/" && r.method === "PATCH",
      );
      expect(patch?.body).toMatchObject({
        allowed_file_types: [
          "pdf", "png", "jpeg", "gif", "webp", "csv", "txt", "md", "docx",
          "xlsx", "pptx",
        ],
      });
    });
  });
});
