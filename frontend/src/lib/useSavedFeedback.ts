import { useCallback, useState } from "react";

/**
 * Saved-feedback state for settings forms. The hook fingerprints the
 * form's current values, so any later edit — including programmatic
 * Markdown-toolbar edits that do not emit a DOM change event — clears
 * stale success copy without per-field reset wiring. If the user reverts
 * to exactly the last saved values, the feedback legitimately reappears.
 */
export function useSavedFeedback(values: unknown) {
  const fingerprint = JSON.stringify(values);
  const [savedFingerprint, setSavedFingerprint] = useState<string | null>(null);

  const markSaved = useCallback((submittedValues: unknown) => {
    setSavedFingerprint(JSON.stringify(submittedValues));
  }, []);
  const reset = useCallback(() => setSavedFingerprint(null), []);

  return {
    saved: savedFingerprint !== null && savedFingerprint === fingerprint,
    markSaved,
    reset,
  };
}
