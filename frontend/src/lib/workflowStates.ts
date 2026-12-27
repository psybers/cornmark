/**
 * Receiving the first learner submission completes the collection phase for
 * workflow-progress purposes. Before prerequisite setup is complete, an
 * always-available collection workspace is parallel rather than current, so
 * it has no state glyph yet.
 */
export function submissionCollectionDone(
  hasSubmissions: boolean,
  setupComplete: boolean,
): boolean | undefined {
  if (hasSubmissions) return true;
  return setupComplete ? false : undefined;
}
