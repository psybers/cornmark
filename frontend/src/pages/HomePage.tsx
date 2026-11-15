import { EmptyState } from "../components/states";

export function HomePage() {
  return (
    <div className="space-y-8">
      <section aria-labelledby="welcome-heading">
        <h1 id="welcome-heading" className="text-2xl font-bold">
          Welcome to Gradely
        </h1>
        <p className="mt-2 text-slate-600">
          Grade PDF exam submissions with question-based rubrics. Course rosters and
          submissions are imported from Canvas; scanned exams are split and matched to
          students before grading.
        </p>
      </section>
      <section aria-labelledby="courses-heading">
        <h2 id="courses-heading" className="mb-3 text-lg font-semibold">
          Courses
        </h2>
        <EmptyState
          title="No courses yet"
          description="Courses appear here after an instructor connects an LMS account and syncs a course roster."
        />
      </section>
    </div>
  );
}
