import { Link } from "react-router";

export function NotFoundPage() {
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-6 text-center">
      <h1 className="text-xl font-semibold">Page not found</h1>
      <p className="mt-2 text-slate-600">The page you requested does not exist.</p>
      <Link to="/" className="mt-4 inline-block rounded bg-slate-800 px-4 py-2 text-sm text-white">
        Back to home
      </Link>
    </div>
  );
}
