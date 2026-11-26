/**
 * Programming-language UI metadata for code projects.
 *
 * Mirrors the backend registries (`apps/projects/languages.py` on the
 * Django side, `gradely_runner/languages/` in the sandbox runner): the
 * `language` field on project payloads selects which copy and field
 * hints the UI shows. Only `python` is registered today; adding a
 * language means adding one entry here plus the backend/runner
 * adapters — no component changes.
 */

export interface LanguageUi {
  /** Registry key stored on project payloads (e.g. `"python"`). */
  name: string;
  /** Display label (e.g. `"Python"`). */
  label: string;
  /** Noun phrase for dependency fields, e.g. `"Python packages"`. */
  dependencyLabel: string;
  /** Placeholder for the dependency-manifest input. */
  requirementsPlaceholder: string;
  /** Hint under function-case argument inputs. */
  argumentHint: string;
  /**
   * Entry-point guard syntax used to break function-name ties at run
   * time (rendered in `<code>`), or null when the language has no
   * equivalent discovery rule.
   */
  entrypointGuard: string | null;
  /** Hint under the matcher-expression input. */
  matcherHint: string;
  /**
   * Name of the language's unit-test runner shown in test-form labels
   * (e.g. `"pytest"`).
   */
  unitTestRunner: string;
}

const PYTHON: LanguageUi = {
  name: "python",
  label: "Python",
  dependencyLabel: "Python packages",
  requirementsPlaceholder: "List packages, one per line, in pip requirements.txt format",
  argumentHint: "Each argument is a Python literal (strings quoted) or a JSON value; validated server-side.",
  entrypointGuard: "if __name__ == '__main__':",
  matcherHint:
    "Safe Python expression evaluated with $result bound to the return value; passes when truthy. Allowed: literals, arithmetic/boolean operators, subscripting, conditionals, and calls to approved builtins plus re, math, json — no imports, lambdas, or comprehensions.",
  unitTestRunner: "pytest",
};

const REGISTRY: Record<string, LanguageUi> = {
  python: PYTHON,
};

/**
 * UI metadata for `language`, falling back to Python for missing or
 * unregistered values so older payloads and future languages degrade
 * gracefully.
 */
export function getLanguageUi(language: string | null | undefined): LanguageUi {
  return (language && REGISTRY[language]) || PYTHON;
}
