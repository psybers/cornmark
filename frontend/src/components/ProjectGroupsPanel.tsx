import { useMemo } from "react";

import {
  createProjectGroup,
  deleteProjectGroup,
  getProjectGroups,
  setProjectGroupMembers,
} from "../api/client";
import { GroupsPanel } from "./GroupsPanel";

/**
 * Staff group management for a group-enabled code project (ADR 0064):
 * lists every group with live members, lets staff create groups and
 * replace member rosters, and deletes groups that never received a
 * submission. Membership changes invalidate review approval/export, so
 * the parent refetches after each mutation via ``onChanged``.
 */
export function ProjectGroupsPanel({
  courseId,
  projectId,
  maxSize,
  onChanged,
}: {
  courseId: string;
  projectId: number;
  maxSize: number | null;
  onChanged: () => void;
}) {
  const api = useMemo(
    () => ({
      load: () => getProjectGroups(courseId, projectId),
      create: (ids: number[]) => createProjectGroup(courseId, projectId, ids),
      setMembers: (groupId: number, ids: number[]) =>
        setProjectGroupMembers(courseId, projectId, groupId, ids),
      remove: (groupId: number) => deleteProjectGroup(courseId, projectId, groupId),
    }),
    [courseId, projectId],
  );
  return <GroupsPanel api={api} maxSize={maxSize} onChanged={onChanged} />;
}
