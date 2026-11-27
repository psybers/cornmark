import { useEffect, useState } from "react";

import { ApiError, getMe } from "../api/client";
import logoUrl from "../assets/logo.svg";
import { LearnerStatus } from "../components/LearnerStatus";
import { CoursesPage } from "./CoursesPage";
import { usePageTitle } from "../lib/usePageTitle";

function SignedOutOverview() {
  return (
    <section aria-labelledby="overview-heading" className="space-y-4">
      <h2 id="overview-heading" className="text-xl font-semibold">
        How Gradely works
      </h2>
      <ol className="list-decimal space-y-2 pl-6 text-slate-700">
        <li>
          Connect your LMS course roster and import submission PDFs — or upload
          scanned exams and verify student matches.
        </li>
        <li>Build question rubrics and grade submissions with decimal scores.</li>
        <li>Review totals and statistics, then export approved scores.</li>
      </ol>
    </section>
  );
}

export function HomePage() {
  // null = session probe in flight; true = anonymous (401); false = signed
  // in or a transient probe failure — CoursesPage surfaces its own errors.
  const [anonymous, setAnonymous] = useState<boolean | null>(null);
  usePageTitle(anonymous ? "Home" : "Courses");

  useEffect(() => {
    let cancelled = false;
    getMe()
      .then(() => {
        if (!cancelled) setAnonymous(false);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setAnonymous(err instanceof ApiError && err.status === 401);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="space-y-8">
      {anonymous === true ? (
        <img src={logoUrl} alt="" className="mx-auto h-56 w-auto" />
      ) : null}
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
      {anonymous === null ? null : anonymous ? (
        <SignedOutOverview />
      ) : (
        <>
          <LearnerStatus />
          <CoursesPage />
        </>
      )}
    </div>
  );
}
