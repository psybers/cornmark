import type { Assignment } from "../api/client";
import {
  canCreateLocalAssignmentInCourse,
  duplicationCourseHasLms,
  type DuplicationCourseRow,
} from "../lib/duplication";
import { formatPoints } from "../lib/points";
import { FieldErrors, fieldErrorProps } from "./formErrors";
import {
  isNewLocalAssignment,
  LocalAssignmentFields,
  NEW_LOCAL_ASSIGNMENT,
} from "./LocalAssignmentFields";

/** Initial target-picker selection for a duplication dialog. Disconnected
 * instructor targets mirror the creation forms by defaulting to a new
 * CornMark-native assignment; every other target starts unselected. */
export function initialDuplicateAssignmentSelection(
  course: DuplicationCourseRow | undefined,
): string {
  return canCreateLocalAssignmentInCourse(course) && !duplicationCourseHasLms(course)
    ? NEW_LOCAL_ASSIGNMENT
    : "";
}

interface DuplicateAssignmentTargetProps {
  selectId: string;
  targetCourse: DuplicationCourseRow | undefined;
  assignments: Assignment[] | null;
  value: string;
  onValueChange: (value: string) => void;
  errorMessages?: string[];
  localFieldsIdPrefix: string;
  newName: string;
  newPoints: string;
  onNewNameChange: (value: string) => void;
  onNewPointsChange: (value: string) => void;
  nameErrorMessages?: string[];
  pointsErrorMessages?: string[];
  unavailableReason: (assignment: Assignment) => string | null;
  /** Subject used in the explanatory sentence, e.g. "The new quiz". */
  linkSubject: string;
  /** Additional target-specific guidance appended after the linkage sentence. */
  additionalHelp?: string;
}

/** Target assignment picker shared by assessment duplication dialogs. It is
 * linkage-aware: disconnected courses are not labelled as LMS-backed, and
 * targets where the instructor may create native assignments offer the same
 * inline creation flow as the ordinary creation forms. */
export function DuplicateAssignmentTarget({
  selectId,
  targetCourse,
  assignments,
  value,
  onValueChange,
  errorMessages,
  localFieldsIdPrefix,
  newName,
  newPoints,
  onNewNameChange,
  onNewPointsChange,
  nameErrorMessages,
  pointsErrorMessages,
  unavailableReason,
  linkSubject,
  additionalHelp,
}: DuplicateAssignmentTargetProps) {
  const hasLms = duplicationCourseHasLms(targetCourse);
  const canCreateLocal = canCreateLocalAssignmentInCourse(targetCourse);
  const targetDescription = !hasLms
    ? canCreateLocal
      ? "a new or existing CornMark assignment"
      : "an existing CornMark assignment"
    : canCreateLocal
      ? "an existing LMS assignment or a new CornMark assignment"
      : "an existing LMS assignment";
  const creationNote =
    hasLms && !canCreateLocal && targetCourse?.lms_provider !== "lti"
      ? " CornMark never creates LMS assignments."
      : "";

  return (
    <div>
      <label htmlFor={selectId} className="block text-sm font-medium">
        {hasLms ? "LMS assignment" : "Assignment"}
      </label>
      <select
        id={selectId}
        required
        value={value}
        onChange={(e) => onValueChange(e.target.value)}
        {...fieldErrorProps(selectId, errorMessages)}
        disabled={assignments === null}
        className="mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm disabled:opacity-50"
      >
        <option value="">
          {assignments === null ? "Loading…" : "Select an assignment…"}
        </option>
        {canCreateLocal ? (
          <option value={NEW_LOCAL_ASSIGNMENT}>+ New CornMark assignment…</option>
        ) : null}
        {(assignments ?? []).map((a) => {
          const reason = unavailableReason(a);
          return (
            <option key={a.id} value={a.id} disabled={reason !== null}>
              {a.name} ({formatPoints(a.points_possible)}){reason ? ` — ${reason}` : ""}
            </option>
          );
        })}
      </select>
      <FieldErrors id={selectId} messages={errorMessages} />
      <p className="mt-1 text-xs text-slate-600">
        {linkSubject} links to {targetDescription}.{creationNote}
        {additionalHelp ? ` ${additionalHelp}` : ""}
      </p>
      {isNewLocalAssignment(value) ? (
        <div className="mt-3">
          <LocalAssignmentFields
            idPrefix={localFieldsIdPrefix}
            name={newName}
            points={newPoints}
            onNameChange={onNewNameChange}
            onPointsChange={onNewPointsChange}
            nameErrors={nameErrorMessages}
            pointsErrors={pointsErrorMessages}
          />
        </div>
      ) : null}
    </div>
  );
}
