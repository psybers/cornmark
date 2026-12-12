import { FieldErrors, fieldErrorProps } from "./formErrors";

export type RegradeWindowMode = "inherit" | "days" | "unlimited";

const inputClass = "mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm";
const labelClass = "block text-sm font-medium";

export function RegradeWindowFields({
  idPrefix,
  mode,
  days,
  allowInherit = true,
  inheritDescription = "Uses the course default and follows later course changes.",
  onModeChange,
  onDaysChange,
  modeErrors,
  daysErrors,
}: {
  idPrefix: string;
  mode: RegradeWindowMode;
  days: string;
  allowInherit?: boolean;
  inheritDescription?: string;
  onModeChange: (mode: RegradeWindowMode) => void;
  onDaysChange: (days: string) => void;
  modeErrors?: string[];
  daysErrors?: string[];
}) {
  return (
    <div className="sm:col-span-2 rounded border border-slate-200 p-3">
      <label htmlFor={`${idPrefix}-mode`} className={labelClass}>
        Regrade request window
      </label>
      <select
        id={`${idPrefix}-mode`}
        value={mode}
        onChange={(e) => onModeChange(e.target.value as RegradeWindowMode)}
        {...fieldErrorProps(`${idPrefix}-mode`, modeErrors)}
        className={`${inputClass} mt-1`}
      >
        {allowInherit ? <option value="inherit">Inherit course default</option> : null}
        <option value="days">Set number of days</option>
        <option value="unlimited">Unlimited</option>
      </select>
      <FieldErrors id={`${idPrefix}-mode`} messages={modeErrors} />
      {mode === "inherit" ? (
        <p className="mt-1 text-xs text-slate-500">{inheritDescription}</p>
      ) : null}
      {mode === "days" ? (
        <div className="mt-3">
          <label htmlFor={`${idPrefix}-days`} className={labelClass}>
            Days after grade release
          </label>
          <input
            id={`${idPrefix}-days`}
            type="number"
            min={0}
            step={1}
            value={days}
            onChange={(e) => onDaysChange(e.target.value)}
            {...fieldErrorProps(`${idPrefix}-days`, daysErrors)}
            className={`${inputClass} mt-1 w-32`}
          />
          <FieldErrors id={`${idPrefix}-days`} messages={daysErrors} />
          <p className="mt-1 text-xs text-slate-500">
            Whole days counted from the grade-release date; the deadline ends at
            11:59 PM in the course timezone. Use 0 to disable new requests.
          </p>
        </div>
      ) : null}
      {mode === "unlimited" ? (
        <p className="mt-1 text-xs text-slate-500">
          Learners can request a regrade at any time after grades are released.
        </p>
      ) : null}
    </div>
  );
}

export function parseWindowDays(value: string): number | null | "invalid" {
  const trimmed = value.trim();
  if (trimmed === "") return "invalid";
  const parsed = Number(trimmed);
  if (!Number.isInteger(parsed) || parsed < 0) return "invalid";
  return parsed;
}

export function assessmentWindowPayload(
  mode: RegradeWindowMode,
  days: string,
): { regrade_request_window_days: number | null; regrade_request_window_unlimited: boolean } | null {
  if (mode === "inherit") {
    return { regrade_request_window_days: null, regrade_request_window_unlimited: false };
  }
  if (mode === "unlimited") {
    return { regrade_request_window_days: null, regrade_request_window_unlimited: true };
  }
  const parsed = parseWindowDays(days);
  if (parsed === "invalid" || parsed === null) return null;
  return { regrade_request_window_days: parsed, regrade_request_window_unlimited: false };
}

export function courseWindowPayload(
  mode: Exclude<RegradeWindowMode, "inherit">,
  days: string,
): { regrade_request_window_days: number; regrade_request_window_unlimited: boolean } | null {
  if (mode === "unlimited") {
    const parsed = parseWindowDays(days);
    return {
      regrade_request_window_days:
        parsed === "invalid" || parsed === null ? 0 : parsed,
      regrade_request_window_unlimited: true,
    };
  }
  const parsed = parseWindowDays(days);
  if (parsed === "invalid" || parsed === null) return null;
  return { regrade_request_window_days: parsed, regrade_request_window_unlimited: false };
}

export function windowModeFromAssessment(days: number | null, unlimited: boolean): RegradeWindowMode {
  if (unlimited) return "unlimited";
  return days === null ? "inherit" : "days";
}

export function windowModeFromCourse(unlimited: boolean): Exclude<RegradeWindowMode, "inherit"> {
  return unlimited ? "unlimited" : "days";
}

export function windowDaysText(days: number | null, unlimited: boolean): string {
  if (unlimited) return "Unlimited";
  if (days === null) return "Course default";
  return days === 0 ? "Disabled" : `${days} day${days === 1 ? "" : "s"}`;
}
