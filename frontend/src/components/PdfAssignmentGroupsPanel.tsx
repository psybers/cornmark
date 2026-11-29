import { useMemo } from "react";

import {
  createPdfAssignmentGroup,
  deletePdfAssignmentGroup,
  getPdfAssignmentGroups,
  setPdfAssignmentGroupMembers,
} from "../api/client";
import { GroupsPanel } from "./GroupsPanel";

/**
 * Staff group management for a group-enabled PDF assignment (ADR 0064
 * parity with code projects): same panel, pdf-assignment endpoints.
 */
export function PdfAssignmentGroupsPanel({
  courseId,
  pdfId,
  maxSize,
  onChanged,
}: {
  courseId: string;
  pdfId: number;
  maxSize: number | null;
  onChanged: () => void;
}) {
  const api = useMemo(
    () => ({
      load: () => getPdfAssignmentGroups(courseId, pdfId),
      create: (ids: number[]) => createPdfAssignmentGroup(courseId, pdfId, ids),
      setMembers: (groupId: number, ids: number[]) =>
        setPdfAssignmentGroupMembers(courseId, pdfId, groupId, ids),
      remove: (groupId: number) => deletePdfAssignmentGroup(courseId, pdfId, groupId),
    }),
    [courseId, pdfId],
  );
  return <GroupsPanel api={api} maxSize={maxSize} onChanged={onChanged} />;
}
