import { useParams } from "react-router";

import { LearnerCoursework } from "../components/LearnerCoursework";
import { HelpLink } from "../components/HelpLink";
import { usePageTitle } from "../lib/usePageTitle";

export function LearnerCodeProjectsPage() {
  usePageTitle("Coursework");
  const { courseId } = useParams<{ courseId: string }>();

  return (
    <div className="space-y-8">
      <div>
        <div className="flex items-center gap-2">
          <h1 className="text-2xl font-bold">Coursework</h1>
          <HelpLink slug="code-projects-learner" />
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Exams, quizzes, PDF assignments, and code projects for your course.
          Open items are ready to work on; upcoming items are visible but
          not yet open; finished work is split by whether your grade has
          been released.
        </p>
      </div>
      <LearnerCoursework key={courseId ?? ""} courseId={courseId ?? ""} />
    </div>
  );
}
