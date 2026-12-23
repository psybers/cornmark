import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
} from "react";

import {
  ApiError,
  createQuizQuestion,
  deleteQuizQuestion,
  getQuizQuestions,
  updateQuizQuestion,
  uploadQuizImage,
  type QuestionsDocument,
  type Quiz,
  type QuizQuestionNode,
  type QuizQuestionUpdateBody,
} from "../api/client";
import { MarkdownField } from "./MarkdownField";
import {
  FieldErrorSummary,
  FieldErrors,
  FormError,
  fieldErrorProps,
  useFormErrors,
  type FieldErrorMap,
  type FieldErrorTargets,
} from "./formErrors";
import { EmptyState, InlineError, InlineLoading } from "./states";
import {
  ALL_QUIZ_FILE_TYPE_TOKENS,
  QUIZ_FILE_TYPES,
} from "../lib/quizFileTypes";
import { Button } from "./Button";
import { formatPoints, sumPoints } from "../lib/points";

interface TreeNode {
  q: QuizQuestionNode;
  children: TreeNode[];
}

const QUESTION_TYPES: { value: string; label: string }[] = [
  { value: "short_answer", label: "Short answer" },
  { value: "essay", label: "Essay" },
  { value: "numeric", label: "Numeric" },
  { value: "file_upload", label: "File upload" },
  { value: "multiple_choice", label: "Multiple choice" },
  { value: "ordering", label: "Ordering" },
  { value: "matching", label: "Matching" },
  { value: "true_false", label: "True/False" },
];

const TYPE_LABELS = new Map(QUESTION_TYPES.map((t) => [t.value, t.label]));

const QUESTION_FIELD_TARGETS: FieldErrorTargets = {
  title: { id: "quiz-question-title", label: "Title" },
  body: { id: "quiz-question-body", label: "Question text" },
  question_type: { id: "quiz-question-kind", label: "Kind" },
  points: { id: "quiz-question-points", label: "Points" },
  selection_mode: { id: "quiz-selection-mode-single", label: "Selection mode" },
  randomize_options: { id: "quiz-randomize-options", label: "Randomize option order" },
  expected: { id: "quiz-question-expected", label: "Expected answer" },
  options: { id: "quiz-question-options", label: "Options" },
  match_items: { id: "quiz-question-match-items", label: "Matching pairs" },
  allowed_file_types: { id: "quiz-question-allowed-file-types", label: "Allowed file types" },
};

/** Types that never take expected answers. */
const MANUAL_TYPES = new Set(["essay", "file_upload"]);
/** Types whose correctness key lives on options/match items, not `expected`. */
const KEY_ON_ITEMS = new Set(["multiple_choice", "ordering", "matching"]);

function buildTree(questions: QuizQuestionNode[]): TreeNode[] {
  const byId = new Map<number, TreeNode>();
  const roots: TreeNode[] = [];
  for (const q of questions) byId.set(q.id, { q, children: [] });
  for (const q of questions) {
    const node = byId.get(q.id)!;
    if (q.parent_id === null) roots.push(node);
    else byId.get(q.parent_id)?.children.push(node);
  }
  return roots;
}

function errorMessage(e: unknown, fallback: string): string {
  if (e instanceof ApiError) {
    const fieldErrors = e.fieldErrors
      ? Object.entries(e.fieldErrors)
          .filter(([k]) => k !== "detail")
          .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`)
          .join("; ")
      : "";
    return fieldErrors ? `${e.message} (${fieldErrors})` : e.message;
  }
  return e instanceof Error ? e.message : fallback;
}

function useTreeIndex(tree: TreeNode[]) {
  return useMemo(() => {
    const parentOf = new Map<number, number | null>();
    const indexOf = new Map<number, number>();
    const sibs = new Map<string, TreeNode[]>();
    const walk = (nodes: TreeNode[], key: string, pid: number | null) => {
      sibs.set(key, nodes);
      nodes.forEach((n, i) => {
        parentOf.set(n.q.id, pid);
        indexOf.set(n.q.id, i);
        walk(n.children, `c-${n.q.id}`, n.q.id);
      });
    };
    walk(tree, "root", null);
    const siblingsOf = (pid: number | null) => sibs.get(pid === null ? "root" : `c-${pid}`) ?? [];
    return { parentOf, indexOf, siblingsOf };
  }, [tree]);
}

type ExpectedState = Record<string, unknown>;

// --- per-type expected-answer editors ---------------------------------------

// Best-effort reversal of the backend's canonical anchoring/escaping so
// unchecking "Enable regular expressions" does not leave "^foo$"-style
// anchors or escaped literals in the accepted-answers list. Patterns that
// were genuine regexes (e.g. "\d{3}") cannot be recovered and stay as typed.
function patternToLiteral(pattern: string): string {
  let p = pattern.trim().replace(/^(\(\?[aiLmsux]+\))+/, "");
  const wrapped = p.match(/^\^\(\?:(.*)\)\$$/);
  if (wrapped) {
    p = wrapped[1];
  } else {
    if (p.startsWith("\\A")) p = p.slice(2);
    else if (p.startsWith("^")) p = p.slice(1);
    const endsAnchor = (suffix: string) => {
      if (!p.endsWith(suffix)) return false;
      let backslashes = 0;
      for (let i = p.length - suffix.length - 1; i >= 0 && p[i] === "\\"; i -= 1) {
        backslashes += 1;
      }
      return backslashes % 2 === 0;
    };
    if (endsAnchor("\\Z")) p = p.slice(0, -2);
    else if (endsAnchor("$")) p = p.slice(0, -1);
  }
  return p.replace(/\\([^a-zA-Z0-9])/g, "$1");
}

function ShortAnswerExpected({
  value,
  onChange,
  error,
}: {
  value: ExpectedState | null;
  onChange: (v: ExpectedState | null) => void;
  error?: string[];
}) {
  const [auto, setAuto] = useState(value !== null);
  const accepted = Array.isArray(value?.accepted) ? (value.accepted as string[]) : [];
  const [answers, setAnswers] = useState(accepted.join("\n"));
  const [regexEnabled, setRegexEnabled] = useState(value?.regex_enabled === true);
  // New/unconfigured short answers default to normalized matching; an
  // explicit false from a saved question is preserved.
  const [stripSpaces, setStripSpaces] = useState(value?.strip_spaces !== false);
  const [lowercase, setLowercase] = useState(value?.lowercase !== false);

  function emit(next: {
    answers?: string;
    regex_enabled?: boolean;
    strip_spaces?: boolean;
    lowercase?: boolean;
    auto?: boolean;
  }) {
    const a = next.auto ?? auto;
    if (!a) {
      onChange(null);
      return;
    }
    onChange({
      accepted: (next.answers ?? answers)
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean),
      strip_spaces: next.strip_spaces ?? stripSpaces,
      lowercase: next.lowercase ?? lowercase,
      regex_enabled: next.regex_enabled ?? regexEnabled,
    });
  }

  return (
    <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-3">
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={auto}
          onChange={(e) => {
            setAuto(e.target.checked);
            emit({ auto: e.target.checked });
          }}
        />
        Auto-grade with accepted answers
      </label>
      {auto ? (
        <>
          <div>
            <label className="block text-xs font-medium text-slate-600">
              {regexEnabled ? "Answer patterns (one per line)" : "Accepted answers (one per line)"}
            </label>
            <textarea
              id="quiz-question-expected"
              aria-label={regexEnabled ? "Answer patterns" : "Accepted answers"}
              rows={3}
              value={answers}
              onChange={(e) => {
                setAnswers(e.target.value);
                emit({ answers: e.target.value });
              }}
              placeholder={regexEnabled ? "^mito(chondria)?$" : undefined}
              {...fieldErrorProps("quiz-question-expected", error)}
              className={`mt-1 w-full rounded border border-slate-300 px-2 py-1 text-sm ${
                regexEnabled ? "font-mono" : ""
              }`}
            />
            <FieldErrors id="quiz-question-expected" messages={error} />
          </div>
          <div className="flex flex-wrap items-center gap-4 text-sm">
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={regexEnabled}
                onChange={(e) => {
                  const enabled = e.target.checked;
                  setRegexEnabled(enabled);
                  if (enabled) {
                    emit({ regex_enabled: true });
                  } else {
                    const literals = answers.split("\n").map(patternToLiteral).join("\n");
                    setAnswers(literals);
                    emit({ answers: literals, regex_enabled: false });
                  }
                }}
              />
              Enable regular expressions
            </label>
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={stripSpaces}
                onChange={(e) => {
                  setStripSpaces(e.target.checked);
                  emit({ strip_spaces: e.target.checked });
                }}
              />
              Strip spaces
            </label>
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={lowercase}
                onChange={(e) => {
                  setLowercase(e.target.checked);
                  emit({ lowercase: e.target.checked });
                }}
              />
              Ignore case
            </label>
          </div>
          {regexEnabled ? (
            <p className="text-xs text-slate-600">
              Each line is a regular expression matched against the whole answer; unanchored
              patterns are anchored automatically.
            </p>
          ) : null}
        </>
      ) : (
        <p className="text-xs text-slate-600">Manually graded.</p>
      )}
    </div>
  );
}

function NumericExpected({
  value,
  onChange,
  error,
}: {
  value: ExpectedState | null;
  onChange: (v: ExpectedState | null) => void;
  error?: string[];
}) {
  const [auto, setAuto] = useState(value !== null);
  const [num, setNum] = useState(typeof value?.value === "string" ? value.value : "");
  const [tol, setTol] = useState(typeof value?.tolerance === "string" ? value.tolerance : "");

  function emit(nextNum: string, nextTol: string) {
    onChange({ value: nextNum, tolerance: nextTol || null });
  }

  return (
    <div className="space-y-2 rounded border border-slate-200 bg-slate-50 p-3">
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={auto}
          onChange={(e) => {
            setAuto(e.target.checked);
            onChange(
              e.target.checked ? { value: num, tolerance: tol || null } : null,
            );
          }}
        />
        Auto-grade with a numeric answer
      </label>
      {auto ? (
        <div className="flex flex-wrap gap-3">
          <label className="text-xs font-medium text-slate-600">
            Value
            <input
              id="quiz-question-expected"
              aria-label="Expected value"
              value={num}
              onChange={(e) => {
                setNum(e.target.value);
                emit(e.target.value, tol);
              }}
              {...fieldErrorProps("quiz-question-expected", error)}
              className="mt-1 block w-28 rounded border border-slate-300 px-2 py-1 text-sm"
            />
            <FieldErrors id="quiz-question-expected" messages={error} />
          </label>
          <label className="text-xs font-medium text-slate-600">
            Tolerance (±, optional)
            <input
              aria-label="Tolerance"
              value={tol}
              onChange={(e) => {
                setTol(e.target.value);
                emit(num, e.target.value);
              }}
              className="mt-1 block w-28 rounded border border-slate-300 px-2 py-1 text-sm"
            />
          </label>
        </div>
      ) : (
        <p className="text-xs text-slate-600">Manually graded.</p>
      )}
    </div>
  );
}

function TrueFalseExpected({
  value,
  onChange,
  error,
}: {
  value: ExpectedState | null;
  onChange: (v: ExpectedState | null) => void;
  error?: string[];
}) {
  return (
    <div className="rounded border border-slate-200 bg-slate-50 p-3">
      <label className="block text-xs font-medium text-slate-600">
        Correct answer
        <select
          id="quiz-question-expected"
          aria-label="Correct answer"
          value={value?.answer === true ? "true" : value?.answer === false ? "false" : ""}
          onChange={(e) =>
            onChange(e.target.value === "" ? null : { answer: e.target.value === "true" })
          }
          {...fieldErrorProps("quiz-question-expected", error)}
          className="mt-1 block rounded border border-slate-300 px-2 py-1 text-sm"
        >
          <option value="">—</option>
          <option value="true">True</option>
          <option value="false">False</option>
        </select>
        <FieldErrors id="quiz-question-expected" messages={error} />
      </label>
    </div>
  );
}

// --- options / match items editors ------------------------------------------

interface OptionDraft {
  text: string;
  is_correct: boolean;
}
interface MatchDraft {
  left: string;
  right: string;
}

function OptionsEditor({
  options,
  selectionMode,
  onChange,
  error,
}: {
  options: OptionDraft[];
  selectionMode: string | null;
  onChange: (opts: OptionDraft[]) => void;
  error?: string[];
}) {
  const multi = selectionMode === "multi";
  const ordering = selectionMode === null;
  return (
    <div className="space-y-1.5 rounded border border-slate-200 bg-slate-50 p-3">
      <p className="text-xs font-medium text-slate-600">
        {ordering
          ? "Items in order — the listed order is the correct sequence."
          : multi
            ? "Check every correct option."
            : "Pick the one correct option."}
      </p>
      {options.map((opt, i) => (
        <div key={i} className="flex items-center gap-2">
          {ordering ? (
            <>
              <span className="w-6 text-center text-xs text-slate-600">{i + 1}</span>
              <Button variant="secondary" size="xs" className="px-1 text-slate-600"
                aria-label={`Move option ${i + 1} up`}
                disabled={i === 0}
                onClick={() =>
                  onChange(
                    options.map((o, j) =>
                      j === i - 1 ? opt : j === i ? options[i - 1] : o,
                    ),
                  )
                }
              >
                ↑
              </Button>
              <Button variant="secondary" size="xs" className="px-1 text-slate-600"
                aria-label={`Move option ${i + 1} down`}
                disabled={i === options.length - 1}
                onClick={() =>
                  onChange(
                    options.map((o, j) =>
                      j === i + 1 ? opt : j === i ? options[i + 1] : o,
                    ),
                  )
                }
              >
                ↓
              </Button>
            </>
          ) : multi ? (
            <input
              type="checkbox"
              aria-label={`Option ${i + 1} correct`}
              checked={opt.is_correct}
              onChange={(e) =>
                onChange(
                  options.map((o, j) => (j === i ? { ...o, is_correct: e.target.checked } : o)),
                )
              }
            />
          ) : (
            <input
              type="radio"
              name="correct-option"
              aria-label={`Option ${i + 1} correct`}
              checked={opt.is_correct}
              onChange={() =>
                onChange(options.map((o, j) => ({ ...o, is_correct: j === i })))
              }
            />
          )}
          <input
            id={i === 0 ? "quiz-question-options" : undefined}
            aria-label={`Option ${i + 1} text`}
            value={opt.text}
            onChange={(e) =>
              onChange(options.map((o, j) => (j === i ? { ...o, text: e.target.value } : o)))
            }
            {...(i === 0 ? fieldErrorProps("quiz-question-options", error) : {})}
            className="flex-1 rounded border border-slate-300 px-2 py-1 text-sm"
          />
          <Button variant="secondary" size="xs" className="px-1.5 text-red-700"
            aria-label={`Remove option ${i + 1}`}
            onClick={() => onChange(options.filter((_, j) => j !== i))}
          >
            ×
          </Button>
        </div>
      ))}
      <FieldErrors id="quiz-question-options" messages={error} />
      <Button
        variant="secondary"
        size="xs"
        id={options.length === 0 ? "quiz-question-options" : undefined}
        type="button"
        onClick={() => onChange([...options, { text: "", is_correct: false }])}
        aria-describedby={options.length === 0 && error?.length ? "quiz-question-options-error" : undefined}
      >
        + Option
      </Button>
    </div>
  );
}

function MatchItemsEditor({
  items,
  onChange,
  error,
}: {
  items: MatchDraft[];
  onChange: (items: MatchDraft[]) => void;
  error?: string[];
}) {
  return (
    <div className="space-y-1.5 rounded border border-slate-200 bg-slate-50 p-3">
      <p className="text-xs font-medium text-slate-600">
        Matching pairs — each left value pairs with the right value on the same row.
      </p>
      {items.map((item, i) => (
        <div key={i} className="flex items-center gap-2">
          <input
            id={i === 0 ? "quiz-question-match-items" : undefined}
            aria-label={`Pair ${i + 1} left`}
            value={item.left}
            onChange={(e) =>
              onChange(items.map((m, j) => (j === i ? { ...m, left: e.target.value } : m)))
            }
            placeholder="Left"
            {...(i === 0 ? fieldErrorProps("quiz-question-match-items", error) : {})}
            className="flex-1 rounded border border-slate-300 px-2 py-1 text-sm"
          />
          <span className="text-slate-600">↔</span>
          <input
            aria-label={`Pair ${i + 1} right`}
            value={item.right}
            onChange={(e) =>
              onChange(items.map((m, j) => (j === i ? { ...m, right: e.target.value } : m)))
            }
            placeholder="Right"
            className="flex-1 rounded border border-slate-300 px-2 py-1 text-sm"
          />
          <Button variant="secondary" size="xs" className="px-1.5 text-red-700"
            aria-label={`Remove pair ${i + 1}`}
            onClick={() => onChange(items.filter((_, j) => j !== i))}
          >
            ×
          </Button>
        </div>
      ))}
      <FieldErrors id="quiz-question-match-items" messages={error} />
      <Button
        variant="secondary"
        size="xs"
        id={items.length === 0 ? "quiz-question-match-items" : undefined}
        type="button"
        onClick={() => onChange([...items, { left: "", right: "" }])}
        aria-describedby={items.length === 0 && error?.length ? "quiz-question-match-items-error" : undefined}
      >
        + Pair
      </Button>
    </div>
  );
}

// --- file-upload allowed types ------------------------------------------------

function AllowedFileTypesEditor({
  value,
  onChange,
  error,
}: {
  value: string[];
  onChange: (tokens: string[]) => void;
  error?: string[];
}) {
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  const listId = useId();
  const boxRef = useRef<HTMLDivElement>(null);
  const remaining = QUIZ_FILE_TYPES.filter((t) => !value.includes(t.token));
  // Selection only applies to chips that still exist.
  const sel = new Set([...selected].filter((t) => value.includes(t)));
  const allSelected = value.length > 0 && sel.size === value.length;
  const isFullSet =
    value.length === ALL_QUIZ_FILE_TYPE_TOKENS.length &&
    ALL_QUIZ_FILE_TYPE_TOKENS.every((t) => value.includes(t));

  function add(raw: string) {
    const needle = raw.trim().toLowerCase();
    if (!needle) return;
    const match = remaining.find(
      (t) => t.label.toLowerCase() === needle || t.token === needle,
    );
    if (match) {
      onChange([...value, match.token]);
      setQuery("");
    }
  }

  function toggleSelect(token: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(token)) {
        next.delete(token);
      } else {
        next.add(token);
      }
      return next;
    });
  }

  function toggleAll() {
    setSelected(allSelected ? new Set() : new Set(value));
    // Move focus into the chips box so Delete/Backspace reaches the
    // keydown handler right after clicking "Select all".
    boxRef.current?.focus();
  }

  function reset() {
    onChange([...ALL_QUIZ_FILE_TYPE_TOKENS]);
    setSelected(new Set());
    setQuery("");
  }

  function removeOne(token: string) {
    onChange(value.filter((x) => x !== token));
    setSelected((prev) => {
      const next = new Set(prev);
      next.delete(token);
      return next;
    });
  }

  function onBoxKeyDown(e: ReactKeyboardEvent<HTMLDivElement>) {
    const target = e.target as HTMLElement;
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "a") {
      // ⌘A / Ctrl+A selects every chip. In the autocomplete input it keeps
      // its native select-text meaning — unless the input is empty, where
      // there's no text to select anyway.
      if (target instanceof HTMLInputElement && target.value !== "") return;
      e.preventDefault();
      setSelected(new Set(value));
      return;
    }
    if (e.key === "Escape") {
      setSelected(new Set());
      return;
    }
    if (e.key !== "Delete" && e.key !== "Backspace") return;
    // Don't hijack Backspace/Delete while the user is editing the input.
    if (target instanceof HTMLInputElement && target.value !== "") return;
    if (sel.size === 0) return;
    e.preventDefault();
    onChange(value.filter((t) => !sel.has(t)));
    setSelected(new Set());
  }

  return (
    <div className="rounded border border-slate-200 bg-slate-50 p-3">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-xs font-medium text-slate-600">Allowed file types</p>
          <p className="mt-0.5 text-xs text-slate-600">
            Learners may upload only these types. The full supported set is shown
            by default — remove the ones you don't want. Click a chip to select
            it, then press Delete to remove several at once (⌘A / Ctrl+A selects
            all).
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-3">
          {!isFullSet ? (
            <Button variant="text" size="xs"
              type="button"
              onClick={reset}
            >
              Reset
            </Button>
          ) : null}
          {value.length > 0 ? (
            <Button variant="text" size="xs"
              type="button"
              onClick={toggleAll}
            >
              {allSelected ? "Clear selection" : "Select all"}
            </Button>
          ) : null}
        </div>
      </div>
      <div
        ref={boxRef}
        tabIndex={-1}
        onKeyDown={onBoxKeyDown}
        className="mt-2 flex flex-wrap items-center gap-1.5 rounded border border-slate-300 bg-white px-2 py-1.5 focus-within:outline-2 focus-within:outline-sky-600"
      >
        {value.map((token) => {
          const t = QUIZ_FILE_TYPES.find((x) => x.token === token);
          const label = t?.label ?? token;
          const isSel = sel.has(token);
          return (
            <span
              key={token}
              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs ${
                isSel ? "bg-sky-700 text-white" : "bg-sky-100 text-sky-900"
              }`}
            >
              <button
                type="button"
                aria-pressed={isSel}
                aria-label={`Select ${label}`}
                onClick={(e) => {
                  toggleSelect(token);
                  // Keep focus on the chip so Delete/Backspace removes the
                  // selection even when the browser didn't focus on click.
                  e.currentTarget.focus();
                }}
                className="rounded-full"
              >
                {label}
              </button>
              <button
                type="button"
                aria-label={`Remove ${label}`}
                onClick={() => removeOne(token)}
                className={`rounded-full px-1 font-semibold ${
                  isSel
                    ? "text-sky-100 hover:bg-sky-500"
                    : "text-sky-700 hover:bg-sky-200"
                }`}
              >
                ×
              </button>
            </span>
          );
        })}
        <input
          id="quiz-question-allowed-file-types"
          aria-label="Add file type"
          list={listId}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            // Datalist selections arrive as the full option label.
            add(e.target.value);
          }}
          placeholder={value.length === 0 ? "Add a type…" : "Filter types…"}
          {...fieldErrorProps("quiz-question-allowed-file-types", error)}
          className="min-w-32 flex-1 bg-transparent px-1 py-0.5 text-sm outline-none"
        />
        <datalist id={listId}>
          {remaining.map((t) => (
            <option key={t.token} value={t.label} />
          ))}
        </datalist>
      </div>
      <FieldErrors id="quiz-question-allowed-file-types" messages={error} />
      {value.length === 0 ? (
        <p className="mt-1 text-xs text-red-700">
          At least one file type is required.
        </p>
      ) : null}
    </div>
  );
}

// --- leaf edit form -----------------------------------------------------------

function QuestionEditForm({
  node,
  busy,
  uploadingImage,
  readOnly = false,
  onSave,
  onCancel,
  onInsertImage,
  fieldErrors,
  clearFieldError,
}: {
  node: TreeNode;
  busy: boolean;
  uploadingImage: boolean;
  /** Published quizzes: show settings without editable controls. */
  readOnly?: boolean;
  onSave: (patch: QuizQuestionUpdateBody) => Promise<boolean>;
  onCancel: () => void;
  onInsertImage: (file: File) => Promise<string | null>;
  fieldErrors: FieldErrorMap;
  clearFieldError: (field: string) => void;
}) {
  const q = node.q;
  const isGroup = q.kind === "group";
  const [kind, setKind] = useState<string>(isGroup ? "group" : (q.question_type ?? "essay"));
  const [title, setTitle] = useState(q.title);
  const [body, setBody] = useState(q.body);
  const [points, setPoints] = useState(q.points ?? "");
  const [selectionMode, setSelectionMode] = useState<string>(q.selection_mode ?? "single");
  const [randomize, setRandomize] = useState(q.randomize_options === true);
  const [expected, setExpected] = useState<ExpectedState | null>(
    (q.expected as ExpectedState | null) ?? null,
  );
  const [options, setOptions] = useState<OptionDraft[]>(
    q.options.map((o) => ({ text: o.text, is_correct: o.is_correct })),
  );
  const [matchItems, setMatchItems] = useState<MatchDraft[]>(
    q.match_items.map((m) => ({ left: m.left, right: m.right })),
  );
  const [allowedTypes, setAllowedTypes] = useState<string[]>(
    q.allowed_file_types ?? ALL_QUIZ_FILE_TYPE_TOKENS,
  );
  const fileRef = useRef<HTMLInputElement>(null);
  const [savedError, setSavedError] = useState(false);
  const [pendingImage, setPendingImage] = useState<File | null>(null);
  const [imageAlt, setImageAlt] = useState("");
  const imageAltHintId = useId();

  const needsOptions = kind === "multiple_choice" || kind === "ordering";
  const needsMatch = kind === "matching";

  /** Filename stem as a starting draft for the alt text — never a good
   * final description (names like IMG_1234 are meaningless), but a
   * convenient starting point the author is expected to replace. */
  function imageStem(file: File): string {
    return file.name
      .replace(/\.[^.]+$/, "")
      .replace(/[-_]+/g, " ")
      .trim();
  }

  function pickImage(file: File | undefined) {
    if (!file) return;
    setPendingImage(file);
    setImageAlt(imageStem(file));
  }

  async function confirmInsertImage() {
    const file = pendingImage;
    if (!file) return;
    // Square brackets would break the Markdown image syntax.
    // A deliberately cleared field falls back to a generic label rather
    // than the meaningless filename stem the guidance warns against.
    const alt = (imageAlt.trim() || "image").replace(/[[\]]/g, "");
    const url = await onInsertImage(file);
    if (url) {
      setBody((prev) => {
        const sep = prev.trim() === "" ? "" : prev.endsWith("\n") ? "\n" : "\n\n";
        return `${prev}${sep}![${alt}](${url})\n`;
      });
      setPendingImage(null);
      setImageAlt("");
    }
  }

  async function save() {
    setSavedError(false);
    const patch: QuizQuestionUpdateBody = {};
    if (title.trim() !== q.title) patch.title = title.trim();
    if (body !== q.body) patch.body = body;
    const becomingLeaf = !isGroup || kind !== "group";
    if (becomingLeaf) {
      // Always send the full type-specific set so a type change clears
      // stale items/expected server-side.
      patch.question_type = kind === "group" ? null : (kind as QuizQuestionUpdateBody["question_type"]);
      patch.selection_mode =
        kind === "multiple_choice"
          ? (selectionMode as QuizQuestionUpdateBody["selection_mode"])
          : null;
      patch.randomize_options =
        kind === "multiple_choice" ? randomize : null;
      patch.points = points.trim() === "" ? null : points.trim();
      patch.allowed_file_types = kind === "file_upload" ? allowedTypes : null;
      if (kind === "group" || MANUAL_TYPES.has(kind) || KEY_ON_ITEMS.has(kind)) {
        patch.expected = null;
        patch.options = needsOptions
          ? options
              .filter((o) => o.text.trim() !== "")
              .map((o) => ({
                text: o.text,
                // Ordering correctness is the authored order; the backend
                // rejects is_correct flags on ordering options.
                is_correct: kind === "ordering" ? false : o.is_correct,
              }))
          : [];
        patch.match_items = needsMatch
          ? matchItems.filter((m) => m.left.trim() !== "" || m.right.trim() !== "")
          : [];
      } else {
        patch.expected = expected;
        patch.options = [];
        patch.match_items = [];
      }
    }
    const ok = await onSave(patch);
    if (!ok) setSavedError(true);
  }

  return (
    <div className="mt-2 space-y-3 rounded border border-sky-200 bg-sky-50/40 p-3">
      <FieldErrorSummary errors={fieldErrors} targets={QUESTION_FIELD_TARGETS} />
      {/* fieldset[disabled] freezes every nested control (inputs, selects,
          MarkdownField toolbar, options/match editors) in one shot. */}
      <fieldset disabled={readOnly} className="contents">
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block text-xs font-medium text-slate-600">
          Title
          <input
            id="quiz-question-title"
            aria-label="Question title"
            value={title}
            onChange={(e) => {
              setTitle(e.target.value);
              clearFieldError("title");
            }}
            {...fieldErrorProps("quiz-question-title", fieldErrors.title)}
            className="mt-1 block w-full rounded border border-slate-300 px-2 py-1 text-sm"
          />
          <FieldErrors id="quiz-question-title" messages={fieldErrors.title} />
        </label>
        <label className="block text-xs font-medium text-slate-600">
          Kind
          <select
            id="quiz-question-kind"
            aria-label="Question kind"
            value={kind}
            onChange={(e) => {
              setKind(e.target.value);
              // Expected-answer shapes differ per type; reset so a stale
              // document from the previous type is never submitted.
              setExpected(null);
              clearFieldError("question_type");
            }}
            {...fieldErrorProps("quiz-question-kind", fieldErrors.question_type)}
            className="mt-1 block w-full rounded border border-slate-300 px-2 py-1 text-sm"
          >
            <option value="group">Group (no question)</option>
            {QUESTION_TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>
          <FieldErrors id="quiz-question-kind" messages={fieldErrors.question_type} />
        </label>
        {kind !== "group" ? (
          <>
            <label className="block text-xs font-medium text-slate-600">
              Points
              <input
                id="quiz-question-points"
                aria-label="Points"
                value={points}
                onChange={(e) => {
                  setPoints(e.target.value);
                  clearFieldError("points");
                }}
                {...fieldErrorProps("quiz-question-points", fieldErrors.points)}
                placeholder="e.g. 2.50"
                className="mt-1 block w-full rounded border border-slate-300 px-2 py-1 text-sm"
              />
              <FieldErrors id="quiz-question-points" messages={fieldErrors.points} />
            </label>
            {kind === "multiple_choice" ? (
              <>
                <fieldset className="block text-xs font-medium text-slate-600">
                  <legend className="mb-1">Selection</legend>
                  <div className="flex items-center gap-4">
                    <label className="flex items-center gap-1.5 font-normal">
                      <input
                        id="quiz-selection-mode-single"
                        type="radio"
                        name={`selection-mode-${q.id}`}
                        aria-label="Select one"
                        checked={selectionMode === "single"}
                        onChange={() => {
                          setSelectionMode("single");
                          clearFieldError("selection_mode");
                        }}
                        {...fieldErrorProps("quiz-selection-mode-single", fieldErrors.selection_mode)}
                      />
                      Select one
                    </label>
                    <label className="flex items-center gap-1.5 font-normal">
                      <input
                        type="radio"
                        name={`selection-mode-${q.id}`}
                        aria-label="Select many"
                        checked={selectionMode === "multi"}
                        onChange={() => setSelectionMode("multi")}
                      />
                      Select many
                    </label>
                  </div>
                  <FieldErrors id="quiz-selection-mode-single" messages={fieldErrors.selection_mode} />
                </fieldset>
                <label className="flex items-center gap-2 self-end pb-1 text-xs font-medium text-slate-600">
                  <input
                    id="quiz-randomize-options"
                    type="checkbox"
                    aria-label="Randomize option order"
                    checked={randomize}
                    onChange={(e) => {
                      setRandomize(e.target.checked);
                      clearFieldError("randomize_options");
                    }}
                    {...fieldErrorProps("quiz-randomize-options", fieldErrors.randomize_options)}
                  />
                  Randomize option order for learners
                  <FieldErrors id="quiz-randomize-options" messages={fieldErrors.randomize_options} />
                </label>
              </>
            ) : null}
          </>
        ) : null}
      </div>

      <div>
        <div className="mb-1 flex items-center justify-between">
          <label htmlFor="quiz-question-body" className="text-xs font-medium text-slate-600">
            {kind === "group" ? "Group notes (Markdown)" : "Question (Markdown)"}
          </label>
          <Button
            variant="secondary"
            size="xs"
            type="button"
            disabled={busy || uploadingImage}
            onClick={() => fileRef.current?.click()}
          >
            {uploadingImage ? "Uploading…" : "Insert image"}
          </Button>
          <input
            ref={fileRef}
            type="file"
            accept="image/png,image/jpeg,image/gif,image/webp"
            className="hidden"
            onChange={(e) => {
              pickImage(e.target.files?.[0]);
              e.target.value = "";
            }}
          />
        </div>
        {pendingImage && !readOnly ? (
          <div className="mb-2 space-y-2 rounded border border-sky-200 bg-sky-50 p-2">
            <label className="block text-xs font-medium text-slate-700">
              Image description (alt text) for {pendingImage.name}
              <input
                autoFocus
                value={imageAlt}
                onChange={(e) => setImageAlt(e.target.value)}
                aria-describedby={imageAltHintId}
                className="mt-1 block w-full rounded border border-slate-300 px-2 py-1 text-sm"
              />
            </label>
            <p id={imageAltHintId} className="text-xs text-slate-600">
              Describe what the image shows for students who cannot see it —
              a filename like "IMG_1234" is not a meaningful description. If
              the image carries essential question content, the description
              must convey it. You can edit the bracketed text in the
              Markdown afterwards.
            </p>
            <div className="flex gap-2">
              <Button
                variant="primary"
                size="xs"
                type="button"
                disabled={busy || uploadingImage}
                onClick={() => void confirmInsertImage()}
              >
                {uploadingImage ? "Uploading…" : "Insert"}
              </Button>
              <Button
                variant="subtle"
                size="xs"
                type="button"
                disabled={uploadingImage}
                onClick={() => {
                  setPendingImage(null);
                  setImageAlt("");
                }}
              >
                Cancel insert
              </Button>
            </div>
          </div>
        ) : null}
        <MarkdownField
          id="quiz-question-body"
          value={body}
          onChange={(value) => {
            setBody(value);
            clearFieldError("body");
          }}
          ariaInvalid={Boolean(fieldErrors.body)}
          ariaDescribedby={fieldErrors.body ? "quiz-question-body-error" : undefined}
          rows={kind === "group" ? 2 : 4}
          preview={false}
        />
        <FieldErrors id="quiz-question-body" messages={fieldErrors.body} />
      </div>

      {kind === "short_answer" ? (
        <ShortAnswerExpected
          value={expected}
          onChange={(value) => {
            setExpected(value);
            clearFieldError("expected");
          }}
          error={fieldErrors.expected}
        />
      ) : null}
      {kind === "numeric" ? (
        <NumericExpected
          value={expected}
          onChange={(value) => {
            setExpected(value);
            clearFieldError("expected");
          }}
          error={fieldErrors.expected}
        />
      ) : null}
      {kind === "true_false" ? (
        <TrueFalseExpected
          value={expected}
          onChange={(value) => {
            setExpected(value);
            clearFieldError("expected");
          }}
          error={fieldErrors.expected}
        />
      ) : null}
      {needsOptions ? (
        <OptionsEditor
          options={options}
          selectionMode={kind === "ordering" ? null : selectionMode}
          onChange={(value) => {
            setOptions(value);
            clearFieldError("options");
          }}
          error={fieldErrors.options}
        />
      ) : null}
      {needsMatch ? (
        <MatchItemsEditor
          items={matchItems}
          onChange={(value) => {
            setMatchItems(value);
            clearFieldError("match_items");
          }}
          error={fieldErrors.match_items}
        />
      ) : null}
      {kind === "file_upload" ? (
        <AllowedFileTypesEditor
          value={allowedTypes}
          onChange={(value) => {
            setAllowedTypes(value);
            clearFieldError("allowed_file_types");
          }}
          error={fieldErrors.allowed_file_types}
        />
      ) : null}
      {MANUAL_TYPES.has(kind) ? (
        <p className="text-xs text-slate-600">This question type is always manually graded.</p>
      ) : null}
      </fieldset>

      {savedError ? (
        <InlineError>Save rejected — check the fields and try again.</InlineError>
      ) : null}
      <div className="flex items-center gap-2">
        {readOnly ? (
          <Button
            variant="secondary"
            size="md"
            type="button"
            onClick={onCancel}
          >
            Close
          </Button>
        ) : (
          <>
            <Button
              variant="primary"
              size="md"
              type="button"
              disabled={
                busy ||
                !title.trim() ||
                (kind === "file_upload" && allowedTypes.length === 0)
              }
              onClick={() => void save()}
            >
              {busy ? "Saving…" : "Save question"}
            </Button>
            <Button
              variant="secondary"
              size="md"
              type="button"
              onClick={onCancel}
            >
              Cancel
            </Button>
          </>
        )}
      </div>
    </div>
  );
}

// --- tree ---------------------------------------------------------------------

interface NodeHandlers {
  questionErrors: FieldErrorMap;
  questionFormError: string | null;
  clearQuestionFieldError: (field: string) => void;
  onMove: (q: QuizQuestionNode, dir: -1 | 1) => void;
  onIndent: (q: QuizQuestionNode) => void;
  onOutdent: (q: QuizQuestionNode) => void;
  onAddChild: (q: QuizQuestionNode, kind: "leaf" | "group") => void;
  onToggleEdit: (id: number) => void;
  onSave: (q: QuizQuestionNode, patch: QuizQuestionUpdateBody) => Promise<boolean>;
  onInsertImage: (file: File) => Promise<string | null>;
  onRequestDelete: (id: number) => void;
  onConfirmDelete: (node: TreeNode) => void;
  onCancelDelete: () => void;
}

function QuestionNodeView({
  node,
  depth,
  siblings,
  index,
  canEdit,
  busy,
  confirmingDelete,
  editingId,
  uploadingImage,
  handlers,
}: {
  node: TreeNode;
  depth: number;
  siblings: TreeNode[];
  index: number;
  canEdit: boolean;
  busy: boolean;
  confirmingDelete: number | null;
  editingId: number | null;
  uploadingImage: boolean;
  handlers: NodeHandlers;
}) {
  const { q } = node;
  const isLeaf = q.kind === "leaf";
  const prevSibling = index > 0 ? siblings[index - 1] : null;
  const hasChildren = node.children.length > 0;
  const editing = editingId === q.id;

  return (
    <li className="rounded border border-slate-200 bg-white px-3 py-2">
      <div className="flex flex-wrap items-center gap-2" style={{ paddingLeft: depth * 20 }}>
        <span className="text-sm font-medium text-slate-800">{q.title}</span>
        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-600">
          {isLeaf ? (TYPE_LABELS.get(q.question_type ?? "") ?? q.question_type) : "Group"}
        </span>
        <span className="text-xs text-slate-600">
          {isLeaf
            ? q.points
              ? `${formatPoints(q.points)}`
              : "no points"
            : hasChildren
              ? "group"
              : "empty group"}
        </span>
        {canEdit ? (
          <span className="ml-auto flex flex-wrap items-center gap-1">
            <Button variant="secondary" size="xs" className="px-1.5 text-slate-600"
              aria-label={`Move ${q.title} up`}
              disabled={busy || index === 0}
              onClick={() => handlers.onMove(q, -1)}
            >
              ↑
            </Button>
            <Button variant="secondary" size="xs" className="px-1.5 text-slate-600"
              aria-label={`Move ${q.title} down`}
              disabled={busy || index === siblings.length - 1}
              onClick={() => handlers.onMove(q, 1)}
            >
              ↓
            </Button>
            <Button variant="secondary" size="xs" className="px-1.5 text-slate-600"
              aria-label={`Indent ${q.title} under previous sibling`}
              disabled={busy || !prevSibling || prevSibling.q.kind !== "group"}
              onClick={() => handlers.onIndent(q)}
            >
              Indent
            </Button>
            <Button variant="secondary" size="xs" className="px-1.5 text-slate-600"
              aria-label={`Outdent ${q.title}`}
              disabled={busy || q.parent_id === null}
              onClick={() => handlers.onOutdent(q)}
            >
              Outdent
            </Button>
            {q.kind === "group" ? (
              <>
                <Button variant="secondary" size="xs" className="px-1.5 text-slate-600"
                  aria-label={`Add question under ${q.title}`}
                  onClick={() => handlers.onAddChild(q, "leaf")}
                  disabled={busy}
                >
                  + Question
                </Button>
                <Button variant="secondary" size="xs" className="px-1.5 text-slate-600"
                  aria-label={`Add group under ${q.title}`}
                  onClick={() => handlers.onAddChild(q, "group")}
                  disabled={busy}
                >
                  + Group
                </Button>
              </>
            ) : null}
            <Button variant="secondary" size="xs" className="px-1.5 text-slate-600"
              aria-label={`${editing ? "Close" : "Edit"} ${q.title}`}
              onClick={() => handlers.onToggleEdit(q.id)}
            >
              {editing ? "Close" : "Edit"}
            </Button>
            {confirmingDelete === q.id ? (
              <span className="flex items-center gap-1 rounded border border-red-200 bg-red-50 px-2 py-0.5 text-xs text-red-800">
                {hasChildren ? "Delete the whole subtree?" : "Delete?"}
                <Button variant="textDanger" size="xs"
                  type="button"
                  aria-label={`Confirm delete ${q.title}`}
                  onClick={() => handlers.onConfirmDelete(node)}
                  disabled={busy}
              className="font-semibold">
                  Confirm
                </Button>
                <Button variant="subtle" size="xs"
                  type="button"
                  aria-label={`Cancel delete ${q.title}`}
                  onClick={handlers.onCancelDelete}
                >
                  Cancel
                </Button>
              </span>
            ) : (
              <Button variant="secondary" size="xs" className="px-1.5 border-red-200 text-red-700"
                aria-label={`Delete ${q.title}`}
                onClick={() => handlers.onRequestDelete(q.id)}
                disabled={busy}
              >
                Delete
              </Button>
            )}
          </span>
        ) : (
          <span className="ml-auto">
            <Button variant="secondary" size="xs" className="px-1.5 text-slate-600"
              aria-label={`${editing ? "Close" : "View"} ${q.title}`}
              onClick={() => handlers.onToggleEdit(q.id)}
            >
              {editing ? "Close" : "View"}
            </Button>
          </span>
        )}
      </div>
      {editing ? (
        <QuestionEditForm
          node={node}
          busy={busy}
          uploadingImage={uploadingImage}
          readOnly={!canEdit}
          onInsertImage={handlers.onInsertImage}
          onSave={(patch) => handlers.onSave(q, patch)}
          onCancel={() => handlers.onToggleEdit(q.id)}
          fieldErrors={handlers.questionErrors}
          clearFieldError={handlers.clearQuestionFieldError}
        />
      ) : null}
      {node.children.length > 0 ? (
        <ul className="mt-2 space-y-1">
          {node.children.map((child, i) => (
            <QuestionNodeView
              key={child.q.id}
              node={child}
              depth={depth + 1}
              siblings={node.children}
              index={i}
              canEdit={canEdit}
              busy={busy}
              confirmingDelete={confirmingDelete}
              editingId={editingId}
              uploadingImage={uploadingImage}
              handlers={handlers}
            />
          ))}
        </ul>
      ) : null}
    </li>
  );
}

// --- public component ---------------------------------------------------------

export function QuizQuestionEditor({
  courseId,
  quiz,
  onQuizChange,
}: {
  courseId: string;
  quiz: Quiz;
  onQuizChange?: (quiz: Quiz) => void;
}) {
  const [doc, setDoc] = useState<QuestionsDocument | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const {
    fieldErrors: questionFieldErrors,
    formError: questionFormError,
    clearFieldError,
    clearErrors,
    applyApiError,
  } = useFormErrors("The change was rejected.");
  const [busy, setBusy] = useState(false);
  const [confirmingDelete, setConfirmingDelete] = useState<number | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [uploadingImage, setUploadingImage] = useState(false);

  const quizId = quiz.id;
  const canEdit = quiz.state === "draft";

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setDoc(await getQuizQuestions(courseId, quizId));
    } catch (e) {
      setError(errorMessage(e, "Failed to load questions."));
    } finally {
      setLoading(false);
    }
  }, [courseId, quizId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  // Question mutations and quiz-level mutations share Quiz.revision as the
  // CAS counter, so every result is mirrored back to the parent quiz to keep
  // settings saves/deletes from going stale.
  const run = useCallback(
    async (
      fn: () => Promise<QuestionsDocument | Quiz>,
      targets: FieldErrorTargets = {},
      message = "The change was rejected.",
    ): Promise<boolean> => {
      setBusy(true);
      setActionError(null);
      clearErrors();
      try {
        const result = await fn();
        if ("questions" in result) {
          const docResult = result as QuestionsDocument;
          setDoc(docResult);
          onQuizChange?.({ ...quiz, revision: docResult.revision });
        } else {
          const quizResult = result as Quiz;
          setDoc((d) => (d ? { ...d, revision: quizResult.revision } : d));
          onQuizChange?.(quizResult);
        }
        return true;
      } catch (e) {
        applyApiError(e, targets, message);
        return false;
      } finally {
        setBusy(false);
      }
    },
    [applyApiError, clearErrors, onQuizChange, quiz],
  );

  const tree = useMemo(() => buildTree(doc?.questions ?? []), [doc]);
  const idx = useTreeIndex(tree);

  const leafTotal = useMemo(
    () =>
      sumPoints((doc?.questions ?? []).filter((q) => q.kind === "leaf").map((q) => q.points)),
    [doc],
  );
  const maxPoints = Number(quiz.points_possible);
  const pointsMatch = Number.isFinite(maxPoints) && Math.abs(Number(leafTotal) - maxPoints) < 0.005;

  // Question mutations and quiz-level mutations share Quiz.revision as the
  // CAS counter; the freshest known value is the maximum of the document and
  // prop revisions (question edits mirror upward via onQuizChange, and
  // settings saves bump the prop independently).
  const revision = doc === null ? undefined : Math.max(doc.revision, quiz.revision);

  const handlers: NodeHandlers = {
    questionErrors: questionFieldErrors,
    questionFormError: questionFormError,
    clearQuestionFieldError: clearFieldError,
    onMove: (q, dir) => {
      if (revision === undefined) return;
      const p = idx.parentOf.get(q.id) ?? null;
      const sibs = idx.siblingsOf(p);
      const ni = (idx.indexOf.get(q.id) ?? 0) + dir;
      if (ni < 0 || ni >= sibs.length) return;
      void run(() =>
        updateQuizQuestion(courseId, quizId, q.id, { position: ni, expected_revision: revision }),
      );
    },
    onIndent: (q) => {
      if (revision === undefined) return;
      const p = idx.parentOf.get(q.id) ?? null;
      const sibs = idx.siblingsOf(p);
      const prev = sibs[(idx.indexOf.get(q.id) ?? 0) - 1];
      if (!prev || prev.q.kind !== "group") return;
      void run(() =>
        updateQuizQuestion(courseId, quizId, q.id, {
          parent_id: prev.q.id,
          expected_revision: revision,
        }),
      );
    },
    onOutdent: (q) => {
      if (revision === undefined) return;
      const p = idx.parentOf.get(q.id);
      if (p === null || p === undefined) return;
      const gp = idx.parentOf.get(p) ?? null;
      const parentIndex = idx.indexOf.get(p) ?? 0;
      void run(() =>
        updateQuizQuestion(courseId, quizId, q.id, {
          parent_id: gp,
          position: parentIndex + 1,
          expected_revision: revision,
        }),
      );
    },
    onAddChild: (q, kind) => {
      if (revision === undefined || q.kind !== "group") return;
      void run(() =>
        createQuizQuestion(courseId, quizId, {
          title: kind === "group" ? "New group" : "New question",
          parent_id: q.id,
          ...(kind === "leaf"
            ? { question_type: "short_answer" as const, points: "1.00" }
            : {}),
          expected_revision: revision,
        }),
      );
    },
    onToggleEdit: (id) => {
      clearErrors();
      setEditingId((cur) => (cur === id ? null : id));
    },
    onSave: async (q, patch) => {
      if (revision === undefined) return false;
      const ok = await run(
        () =>
          updateQuizQuestion(courseId, quizId, q.id, { ...patch, expected_revision: revision }),
        QUESTION_FIELD_TARGETS,
        "The question was rejected.",
      );
      if (ok) setEditingId(null);
      return ok;
    },
    onInsertImage: async (file) => {
      setUploadingImage(true);
      try {
        const image = await uploadQuizImage(courseId, quizId, file);
        return image.url;
      } catch (e) {
        setActionError(errorMessage(e, "Image upload failed."));
        return null;
      } finally {
        setUploadingImage(false);
      }
    },
    onRequestDelete: (id) => setConfirmingDelete(id),
    onConfirmDelete: (node) => {
      if (revision === undefined) return;
      setConfirmingDelete(null);
      void run(() =>
        deleteQuizQuestion(courseId, quizId, node.q.id, {
          expected_revision: revision,
          confirm_subtree: node.children.length > 0,
        }),
      );
    },
    onCancelDelete: () => setConfirmingDelete(null),
  };

  if (loading) {
    return <InlineLoading as="p" label="Loading questions…" />;
  }
  if (error) {
    return (
      <InlineError>{error}</InlineError>
    );
  }
  if (!doc) return null;

  return (
    <section className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-slate-800">Questions</h2>
          <p className="mt-0.5 text-xs text-slate-600">
            Leaf total <strong>{formatPoints(leafTotal)}</strong> / maximum <strong>{formatPoints(quiz.points_possible)}</strong>{" "}
            {pointsMatch ? "— totals match" : "— totals differ"}
            {canEdit
              ? " (draft — publish from Settings when ready)"
              : " (published — use Settings to unpublish before editing)"}
          </p>
        </div>
        {canEdit ? (
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="primary"
              size="md"
              type="button"
              disabled={busy}
              onClick={() =>
                void run(() =>
                  createQuizQuestion(courseId, quizId, {
                    title: "New question",
                    question_type: "short_answer",
                    points: "1.00",
                    expected_revision: revision,
                  }),
                )
              }
            >
              + Question
            </Button>
            <Button
              variant="secondary"
              size="md"
              type="button"
              disabled={busy}
              onClick={() =>
                void run(() =>
                  createQuizQuestion(courseId, quizId, {
                    title: "New group",
                    expected_revision: revision,
                  }),
                )
              }
            >
              + Group
            </Button>
          </div>
        ) : null}
      </div>

      <FormError
        message={questionFormError ?? actionError}
        className="rounded border border-red-200 bg-red-50 p-2 text-sm text-red-800"
      />

      {doc.questions.length === 0 ? (
        <EmptyState
          title="No questions yet"
          description={
            canEdit ? "Add questions to build this quiz." : "An instructor has not added questions yet."
          }
        />
      ) : (
        <ul className="space-y-1">
          {tree.map((node, i) => (
            <QuestionNodeView
              key={node.q.id}
              node={node}
              depth={0}
              siblings={tree}
              index={i}
              canEdit={canEdit}
              busy={busy}
              confirmingDelete={confirmingDelete}
              editingId={editingId}
              uploadingImage={uploadingImage}
              handlers={handlers}
            />
          ))}
        </ul>
      )}
    </section>
  );
}
