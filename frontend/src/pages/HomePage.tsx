import { CoursesPage } from "./CoursesPage";

export function HomePage() {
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
