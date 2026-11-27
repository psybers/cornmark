import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router";

import { ApiError, listLearnerProjects, type LearnerProject } from "../api/client";
import { HelpLink } from "../components/HelpLink";
import { EmptyState, ErrorState, LoadingState } from "../components/states";
import { formatDateTimeInTimeZone } from "../lib/timezone";
import { usePageTitle } from "../lib/usePageTitle";

function errorDetail(e: unknown, fallback: string): string {
  if (e instanceof ApiError) return e.message;
  return e instanceof Error ? e.message : fallback;
}

export function LearnerCodeProjectsPage() {
  usePageTitle("Code projects");
  const { courseId } = useParams<{ courseId: string }>();
  const [projects, setProjects] = useState<LearnerProject[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!courseId) return;
    try {
      setProjects(await listLearnerProjects(courseId));
      setError(null);
    } catch (e) {
      setError(errorDetail(e, "Failed to load code projects."));
    }
  }, [courseId]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  if (error && !projects) {
    return <ErrorState detail={error} onRetry={() => void load()} />;
  }
  if (!projects) {
    return <LoadingState label="Loading code projects…" />;
  }

  return (
    <div className="space-y-6">
      <div>
        <div className="flex items-center gap-2">
          <h1 className="text-2xl font-bold">Code projects</h1>
          <HelpLink slug="code-projects-learner" />
        </div>
        <p className="mt-1 text-sm text-slate-600">
          Published code projects for your course. Submit your source archive and
          review feedback once results are released.
        </p>
      </div>
      {projects.length === 0 ? (
        <EmptyState
          title="No published projects"
          description="Your instructor has not published any code projects yet."
        />
      ) : (
        <ul className="space-y-3">
          {projects.map((p) => (
            <li
              key={p.id}
              className="rounded-lg border border-slate-200 bg-white p-5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-lg font-semibold">{p.assignment_name}</h2>
                  <p className="text-sm text-slate-600">
                    {[
                      p.open_at
                        ? `Opens ${formatDateTimeInTimeZone(p.open_at, p.time_zone)}`
                        : null,
                      p.due_at
                        ? `Due ${formatDateTimeInTimeZone(p.due_at, p.time_zone)}`
                        : null,
                      p.attempt_limit === null
                        ? "Unlimited attempts"
                        : p.attempts_remaining === 0
                          ? `All ${p.attempt_limit} attempt${p.attempt_limit === 1 ? "" : "s"} used`
                          : `${p.attempts_remaining} of ${p.attempt_limit} attempt${p.attempt_limit === 1 ? "" : "s"} remaining`,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                </div>
                <Link
                  to={`/learner/courses/${courseId}/code-projects/${p.id}`}
                  className="rounded bg-sky-700 px-4 py-2 text-sm font-medium text-white hover:bg-sky-800"
                >
                  Open project
                </Link>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
