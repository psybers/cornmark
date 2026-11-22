import { CoursesPage } from "./CoursesPage";
import { usePageTitle } from "../lib/usePageTitle";

export function HomePage() {
  usePageTitle("Courses");
  return (
    <div className="space-y-8">
      <section aria-labelledby="welcome-heading">
        <h1 id="welcome-heading" className="text-2xl font-bold">
          Welcome to Gradely
        </h1>
        <p className="text-slate-600">
          Grade PDF exam submissions with question-based rubrics. Course rosters and
          submissions are imported from Canvas; scanned exams are split and matched to
          students before grading.
        </p>
      </section>
      <CoursesPage />
    </div>
  );
}
