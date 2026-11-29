import { Navigate, useParams } from "react-router";

import { learnerCourseworkPath } from "../lib/coursePaths";

export function LearnerCourseworkRedirect() {
  const { courseId } = useParams<{ courseId: string }>();
  if (!courseId) return <Navigate to="/" replace />;
  return <Navigate to={learnerCourseworkPath(courseId)} replace />;
}
