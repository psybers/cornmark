import { useEffect, useState } from "react";
import { Link } from "react-router";
import type { ReactNode } from "react";

import { ApiError, getMe, type CurrentUser } from "../api/client";
import logoUrl from "../assets/logo.svg";
import { LearnerCourses } from "../components/LearnerCourses";
import { HelpLink } from "../components/HelpLink";
import { CoursesPage } from "./CoursesPage";
import { usePageTitle } from "../lib/usePageTitle";

function FeatureIcon({ children }: { children: ReactNode }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      className="h-6 w-6 text-indigo-600"
    >
      {children}
    </svg>
  );
}

const FEATURES: { title: string; body: string; icon: ReactNode }[] = [
  {
    title: "Canvas course sync",
    body: "Pull rosters and submission PDFs straight from Canvas, then export approved totals back to the gradebook — no spreadsheet round-trips.",
    icon: (
      <FeatureIcon>
        <path d="M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3m0 18h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2h3" />
        <path d="M8 12h8" />
      </FeatureIcon>
    ),
  },
  {
    title: "Scanned exam intake",
    body: "Upload batches of scanned exams, split them by your template, and get OCR-suggested student matches you can verify or override.",
    icon: (
      <FeatureIcon>
        <path d="M6 3h9l4 4v14a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Z" />
        <path d="M14 3v5h5M9 13h6M9 17h6" />
      </FeatureIcon>
    ),
  },
  {
    title: "Rubric-based grading",
    body: "Build question outlines with additive or deductive rubrics, then grade question-by-question with decimal scores and per-question comments.",
    icon: (
      <FeatureIcon>
        <path d="M9 11l3 3L22 4" />
        <path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" />
      </FeatureIcon>
    ),
  },
  {
    title: "Team grading, safely",
    body: "Instructors and TAs grade the same course at once. Revision checks keep concurrent edits from silently overwriting each other.",
    icon: (
      <FeatureIcon>
        <circle cx="9" cy="8" r="3.5" />
        <path d="M2.5 20c.8-3.5 3.4-5.5 6.5-5.5s5.7 2 6.5 5.5" />
        <circle cx="17.5" cy="9" r="2.5" />
        <path d="M16 14.7c2.6.3 4.6 2 5.3 4.8" />
      </FeatureIcon>
    ),
  },
  {
    title: "Similar-answer grouping",
    body: "Cluster look-alike answers per question and grade a whole group at once — every student's result stays individually editable.",
    icon: (
      <FeatureIcon>
        <rect x="3" y="3" width="7" height="7" rx="1.5" />
        <rect x="14" y="3" width="7" height="7" rx="1.5" />
        <rect x="3" y="14" width="7" height="7" rx="1.5" />
        <rect x="14" y="14" width="7" height="7" rx="1.5" />
      </FeatureIcon>
    ),
  },
  {
    title: "Code project grading",
    body: "Students submit Python projects, your tests and criteria run in an isolated grader, and you release feedback when you're ready.",
    icon: (
      <FeatureIcon>
        <path d="M8 6 3 12l5 6M16 6l5 6-5 6" />
      </FeatureIcon>
    ),
  },
];

function SignedOutLanding() {
  return (
    <div className="space-y-12">
      <section
        aria-labelledby="hero-heading"
        className="rounded-2xl bg-gradient-to-br from-indigo-600 via-indigo-700 to-slate-900 px-6 py-12 text-center text-white sm:px-12"
      >
        <img src={logoUrl} alt="" className="mx-auto h-20 w-auto" />
        <h1
          id="hero-heading"
          className="mx-auto mt-4 max-w-2xl text-3xl font-bold sm:text-4xl"
        >
          Grade exams and code projects without the spreadsheet gymnastics
        </h1>
        <p className="mx-auto mt-4 max-w-2xl text-indigo-100">
          CornMark connects to your Canvas course, turns PDFs and scanned
          handwritten exams into student-matched submissions, and gives your
          grading team question-based rubrics, similar-answer grouping, and
          isolated code-project grading — all in one place.
        </p>
        <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
          <Link
            to="/login"
            className="rounded-lg bg-white px-6 py-3 text-sm font-semibold text-indigo-700 shadow hover:bg-indigo-50"
          >
            Log in
          </Link>
          <Link
            to="/register"
            className="rounded-lg border border-indigo-200 px-6 py-3 text-sm font-semibold text-white hover:bg-white/10"
          >
            Register for code projects
          </Link>
        </div>
      </section>

      <section aria-labelledby="features-heading" className="space-y-6">
        <div className="text-center">
          <h2 id="features-heading" className="text-2xl font-bold">
            One tool for the whole grading workflow
          </h2>
          <p className="mx-auto mt-2 max-w-2xl text-slate-600">
            From roster sync to published scores, CornMark covers the whole
            workflow for paper exams and programming assignments.
          </p>
        </div>
        <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map((feature) => (
            <li
              key={feature.title}
              className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
            >
              <div className="flex items-center gap-3">
                {feature.icon}
                <h3 className="text-base font-semibold">{feature.title}</h3>
              </div>
              <p className="mt-3 text-sm leading-6 text-slate-600">
                {feature.body}
              </p>
            </li>
          ))}
        </ul>
      </section>

      <section
        aria-labelledby="how-heading"
        className="rounded-xl border border-slate-200 bg-white p-6"
      >
        <h2 id="how-heading" className="text-xl font-semibold">
          How CornMark works
        </h2>
        <ol className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <li>
            <p className="font-semibold text-slate-900">Connect &amp; sync</p>
            <p className="mt-1 text-sm text-slate-600">
              Link your Canvas course to pull the roster and submission PDFs.
            </p>
          </li>
          <li>
            <p className="font-semibold text-slate-900">Prepare</p>
            <p className="mt-1 text-sm text-slate-600">
              Match scanned exams to students, then build outlines and rubrics.
            </p>
          </li>
          <li>
            <p className="font-semibold text-slate-900">Grade</p>
            <p className="mt-1 text-sm text-slate-600">
              Grade solo or as a team — group similar answers to move faster.
            </p>
          </li>
          <li>
            <p className="font-semibold text-slate-900">Review &amp; export</p>
            <p className="mt-1 text-sm text-slate-600">
              Check statistics, approve totals, and send scores to Canvas.
            </p>
          </li>
        </ol>
      </section>
    </div>
  );
}

export function HomePage() {
  // null = session probe in flight; true = anonymous (401); false = signed
  // in or a transient probe failure — CoursesPage surfaces its own errors.
  const [anonymous, setAnonymous] = useState<boolean | null>(null);
  const [user, setUser] = useState<CurrentUser | null>(null);
  usePageTitle(anonymous === true ? "Exam & code project grading" : "Courses");

  useEffect(() => {
    let cancelled = false;
    getMe()
      .then((me) => {
        if (cancelled) return;
        setAnonymous(false);
        setUser(me);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setAnonymous(err instanceof ApiError && err.status === 401);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return anonymous === true ? (
    <SignedOutLanding />
  ) : (
    <div className="space-y-8">
      <section aria-labelledby="welcome-heading">
        <div className="flex items-center gap-2">
          <h1 id="welcome-heading" className="text-2xl font-bold">
            Welcome to CornMark
          </h1>
          <HelpLink slug="welcome" />
        </div>
        <p className="text-slate-600">
          Grade PDF exam submissions with question-based rubrics, and Python
          code projects with isolated test grading. Course rosters and
          submissions are imported from Canvas; scanned exams are split and
          matched to students before grading.
        </p>
      </section>
      {anonymous === null ? null : (
        <>
          {/* A failed session probe leaves `user` null: show the learner
              list too — it self-fetches and hides on 404 — so learners
              aren't stranded on the staff empty state during the outage. */}
          {user === null || user.is_learner ? <LearnerCourses /> : null}
          {user?.is_learner ? null : <CoursesPage />}
        </>
      )}
    </div>
  );
}
