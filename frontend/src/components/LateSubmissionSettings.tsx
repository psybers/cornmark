import { useState } from "react";

import { formatInTimeZone, parseInTimeZone } from "../lib/timezone";
import { FieldErrors, fieldErrorProps } from "./formErrors";
import { formatPoints } from "../lib/points";

const inputClass = "mt-1 w-full rounded border border-slate-300 px-2 py-1.5 text-sm";
const labelClass = "block text-sm font-medium";
const helpClass = "mt-1 text-xs text-slate-600";

export type LatePenaltyPreset =
  | "none"
  | "lenient"
  | "standard"
  | "strict"
  | "flat"
  | "custom";

export type LatePenaltyKind = "one_time" | "increasing" | "thresholds";
export type LatePenaltyUnit = "percent" | "points";
export type LatePenaltyBase = "earned" | "possible";

export interface LateThresholdRow {
  afterHours: string;
  amount: string;
}

export interface LatePenaltyCustomForm {
  kind: LatePenaltyKind;
  unit: LatePenaltyUnit;
  amount: string;
  intervalHours: string;
  thresholds: LateThresholdRow[];
  percentBase: LatePenaltyBase;
  /** Empty string means unlimited. */
  maxPenalty: string;
  maxPenaltyUnit: LatePenaltyUnit;
  graceMinutes: string;
}

export interface LateSubmissionFormValue {
  allowLate: boolean;
  /** ``datetime-local`` value in the display time zone; "" = no cutoff. */
  cutoff: string;
  penaltyPreset: LatePenaltyPreset;
  custom: LatePenaltyCustomForm;
}

export interface LateSubmissionDocument {
  allow_late_submissions?: boolean | null;
  late_cutoff_at?: string | null;
  late_penalty?: unknown;
}

const DEFAULT_CUSTOM: LatePenaltyCustomForm = {
  kind: "increasing",
  unit: "percent",
  amount: "10",
  intervalHours: "24",
  thresholds: [{ afterHours: "24", amount: "10" }],
  percentBase: "earned",
  maxPenalty: "",
  maxPenaltyUnit: "percent",
  graceMinutes: "0",
};

export function lateFormFromDocument(
  doc: LateSubmissionDocument,
  timeZone?: string | null,
): LateSubmissionFormValue {
  const penalty =
    doc.late_penalty && typeof doc.late_penalty === "object"
      ? (doc.late_penalty as Record<string, unknown>)
      : null;
  const preset = (penalty?.preset as string | undefined) ?? "none";
  const isCustom = preset === "custom";
  const custom: LatePenaltyCustomForm = isCustom
    ? {
        kind: (penalty?.kind as LatePenaltyKind) ?? "increasing",
        unit: (penalty?.unit as LatePenaltyUnit) ?? "percent",
        amount: String(penalty?.amount ?? "10"),
        intervalHours: String(penalty?.interval_hours ?? "24"),
        thresholds: Array.isArray(penalty?.thresholds)
          ? (penalty.thresholds as { after_hours?: string; amount?: string }[]).map(
              (t) => ({
                afterHours: String(t.after_hours ?? "24"),
                amount: String(t.amount ?? "10"),
              }),
            )
          : DEFAULT_CUSTOM.thresholds,
        percentBase: (penalty?.percent_base as LatePenaltyBase) ?? "earned",
        maxPenalty:
          penalty?.max_penalty === null || penalty?.max_penalty === undefined
            ? ""
            : String(penalty.max_penalty),
        maxPenaltyUnit: (penalty?.max_penalty_unit as LatePenaltyUnit) ?? "percent",
        graceMinutes: String(penalty?.grace_minutes ?? 0),
      }
    : { ...DEFAULT_CUSTOM };
  return {
    allowLate: Boolean(doc.allow_late_submissions),
    cutoff: doc.late_cutoff_at ? formatInTimeZone(doc.late_cutoff_at, timeZone) : "",
    penaltyPreset: (preset as LatePenaltyPreset) || "none",
    custom,
  };
}

/** Serialize the form into the API payload for create/update bodies. */
export function latePayloadFromForm(
  value: LateSubmissionFormValue,
  timeZone?: string | null,
): {
  allow_late_submissions: boolean;
  late_cutoff_at: string | null;
  late_penalty: Record<string, unknown>;
} {
  const { custom } = value;
  let late_penalty: Record<string, unknown>;
  if (!value.allowLate || value.penaltyPreset === "none") {
    late_penalty = { preset: "none" };
  } else if (value.penaltyPreset !== "custom") {
    late_penalty = { preset: value.penaltyPreset };
  } else {
    late_penalty = {
      preset: "custom",
      kind: custom.kind,
      unit: custom.unit,
      amount: custom.amount,
      percent_base: custom.unit === "percent" ? custom.percentBase : null,
      interval_hours: custom.kind === "increasing" ? custom.intervalHours : null,
      thresholds:
        custom.kind === "thresholds"
          ? custom.thresholds.map((t) => ({
              after_hours: t.afterHours,
              amount: t.amount,
            }))
          : null,
      max_penalty: custom.maxPenalty === "" ? null : custom.maxPenalty,
      max_penalty_unit:
        custom.maxPenalty === "" ? null : custom.maxPenaltyUnit,
      grace_minutes: custom.graceMinutes === "" ? 0 : Number(custom.graceMinutes),
    };
  }
  return {
    allow_late_submissions: value.allowLate,
    late_cutoff_at: value.allowLate
      ? parseInTimeZone(value.cutoff, timeZone)
      : null,
    late_penalty,
  };
}

const PRESET_OPTIONS: { value: LatePenaltyPreset; label: string; hint: string }[] = [
  { value: "none", label: "No Penalty", hint: "Late work is accepted with no deduction." },
  {
    value: "lenient",
    label: "Lenient",
    hint: "5% of the earned score per day late, capped at 25%.",
  },
  {
    value: "standard",
    label: "Standard",
    hint: "10% of the earned score per day late, capped at 50%.",
  },
  {
    value: "strict",
    label: "Strict",
    hint: "10% of the earned score per day late, capped at 100%.",
  },
  {
    value: "flat",
    label: "Flat",
    hint: "One-time 10% deduction for any late submission.",
  },
  { value: "custom", label: "Custom Penalty", hint: "Configure the deduction yourself." },
];

const KIND_OPTIONS: { value: LatePenaltyKind; label: string; hint: string }[] = [
  {
    value: "one_time",
    label: "One-Time Deduction",
    hint: "A single deduction applied once, however late the submission is.",
  },
  {
    value: "increasing",
    label: "Increasing Penalty",
    hint: "The deduction grows by the amount for every interval elapsed.",
  },
  {
    value: "thresholds",
    label: "Timed Thresholds",
    hint: "Fixed deductions once the submission is late by each threshold.",
  },
];

function num(value: string): boolean {
  return value.trim() !== "" && Number.isFinite(Number(value));
}

export function LateSubmissionSettings({
  idPrefix,
  value,
  onChange,
  cutoffErrors,
  penaltyErrors,
}: {
  idPrefix: string;
  value: LateSubmissionFormValue;
  onChange: (next: LateSubmissionFormValue) => void;
  cutoffErrors?: string[];
  penaltyErrors?: string[];
}) {
  const { custom } = value;
  const [newThreshold, setNewThreshold] = useState({ afterHours: "", amount: "" });

  function setCustom(patch: Partial<LatePenaltyCustomForm>) {
    onChange({ ...value, custom: { ...custom, ...patch } });
  }

  function addThreshold() {
    if (!num(newThreshold.afterHours) || !num(newThreshold.amount)) return;
    setCustom({
      thresholds: [...custom.thresholds, { ...newThreshold }],
    });
    setNewThreshold({ afterHours: "", amount: "" });
  }

  const amountUnitLabel = custom.unit === "percent" ? "%" : "points";
  const formatThresholdAmount = (amount: string) =>
    custom.unit === "percent" ? `${amount}%` : formatPoints(amount);

  return (
    <fieldset className="space-y-3 rounded border border-slate-200 p-4">
      <legend className="px-1 text-sm font-semibold">Late submissions</legend>
      <label className="flex items-center gap-2 text-sm">
        <input
          id={`${idPrefix}-allow-late`}
          type="checkbox"
          checked={value.allowLate}
          onChange={(e) => onChange({ ...value, allowLate: e.target.checked })}
        />
        <span>Allow late submissions</span>
      </label>
      {value.allowLate ? (
        <>
          <div>
            <label htmlFor={`${idPrefix}-late-cutoff`} className={labelClass}>
              Late submission cutoff (optional)
            </label>
            <input
              id={`${idPrefix}-late-cutoff`}
              type="datetime-local"
              value={value.cutoff}
              onChange={(e) => onChange({ ...value, cutoff: e.target.value })}
              {...fieldErrorProps(`${idPrefix}-late-cutoff`, cutoffErrors)}
              className={inputClass}
            />
            <FieldErrors id={`${idPrefix}-late-cutoff`} messages={cutoffErrors} />
            <p className={helpClass}>
              Leave blank to accept late work with no cutoff. When set, it must be
              later than the due date.
            </p>
          </div>
          <div>
            <label htmlFor={`${idPrefix}-late-penalty`} className={labelClass}>
              Late submission penalty
            </label>
            <select
              id={`${idPrefix}-late-penalty`}
              value={value.penaltyPreset}
              onChange={(e) =>
                onChange({
                  ...value,
                  penaltyPreset: e.target.value as LatePenaltyPreset,
                })
              }
              {...fieldErrorProps(`${idPrefix}-late-penalty`, penaltyErrors)}
              className={inputClass}
            >
              {PRESET_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            <FieldErrors id={`${idPrefix}-late-penalty`} messages={penaltyErrors} />
            <p className={helpClass}>
              {PRESET_OPTIONS.find((o) => o.value === value.penaltyPreset)?.hint}
            </p>
          </div>
          {value.penaltyPreset === "custom" ? (
            <div className="space-y-3 rounded border border-slate-100 bg-slate-50 p-3">
              <div>
                <label htmlFor={`${idPrefix}-penalty-kind`} className={labelClass}>
                  Penalty type
                </label>
                <select
                  id={`${idPrefix}-penalty-kind`}
                  value={custom.kind}
                  onChange={(e) =>
                    setCustom({ kind: e.target.value as LatePenaltyKind })
                  }
                  className={inputClass}
                >
                  {KIND_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
                <p className={helpClass}>
                  {KIND_OPTIONS.find((o) => o.value === custom.kind)?.hint}
                </p>
              </div>
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor={`${idPrefix}-penalty-amount`} className={labelClass}>
                    {custom.kind === "increasing"
                      ? "Deduction per interval"
                      : "Deduction amount"}
                  </label>
                  <div className="mt-1 flex gap-2">
                    <input
                      id={`${idPrefix}-penalty-amount`}
                      type="number"
                      min={0}
                      step="0.01"
                      value={custom.amount}
                      onChange={(e) => setCustom({ amount: e.target.value })}
                      className="w-full rounded border border-slate-300 px-2 py-1.5 text-sm"
                    />
                    <select
                      aria-label="Amount unit"
                      value={custom.unit}
                      onChange={(e) =>
                        setCustom({ unit: e.target.value as LatePenaltyUnit })
                      }
                      className="rounded border border-slate-300 px-2 py-1.5 text-sm"
                    >
                      <option value="percent">%</option>
                      <option value="points">Points</option>
                    </select>
                  </div>
                  <p className={helpClass}>
                    {custom.unit === "percent"
                      ? "Percentage of the score base selected below."
                      : "Fixed points deducted from the final score."}
                  </p>
                </div>
                {custom.kind === "increasing" ? (
                  <div>
                    <label
                      htmlFor={`${idPrefix}-penalty-interval`}
                      className={labelClass}
                    >
                      Interval (hours)
                    </label>
                    <input
                      id={`${idPrefix}-penalty-interval`}
                      type="number"
                      min={1}
                      step="0.5"
                      value={custom.intervalHours}
                      onChange={(e) =>
                        setCustom({ intervalHours: e.target.value })
                      }
                      className={inputClass}
                    />
                    <p className={helpClass}>
                      The deduction repeats once per begun interval after the
                      grace period.
                    </p>
                  </div>
                ) : null}
              </div>
              {custom.kind === "thresholds" ? (
                <div>
                  <span className={labelClass}>Timed thresholds</span>
                  <p className={helpClass}>
                    The largest threshold the submission has passed determines
                    the deduction. Amounts use {amountUnitLabel}.
                  </p>
                  <ul className="mt-2 space-y-1">
                    {custom.thresholds.map((t, i) => (
                      <li
                        key={i}
                        className="flex items-center gap-2 text-sm"
                      >
                        <span>
                          After {t.afterHours}h late → {formatThresholdAmount(t.amount)}
                        </span>
                        <button
                          type="button"
                          className="text-red-600 hover:underline"
                          onClick={() =>
                            setCustom({
                              thresholds: custom.thresholds.filter(
                                (_, j) => j !== i,
                              ),
                            })
                          }
                        >
                          Remove
                        </button>
                      </li>
                    ))}
                  </ul>
                  <div className="mt-2 flex items-end gap-2">
                    <div>
                      <label
                        htmlFor={`${idPrefix}-threshold-hours`}
                        className="block text-xs font-medium"
                      >
                        Hours late
                      </label>
                      <input
                        id={`${idPrefix}-threshold-hours`}
                        type="number"
                        min={0}
                        step="0.5"
                        value={newThreshold.afterHours}
                        onChange={(e) =>
                          setNewThreshold({
                            ...newThreshold,
                            afterHours: e.target.value,
                          })
                        }
                        className="mt-1 w-28 rounded border border-slate-300 px-2 py-1 text-sm"
                      />
                    </div>
                    <div>
                      <label
                        htmlFor={`${idPrefix}-threshold-amount`}
                        className="block text-xs font-medium"
                      >
                        Deduction ({amountUnitLabel})
                      </label>
                      <input
                        id={`${idPrefix}-threshold-amount`}
                        type="number"
                        min={0}
                        step="0.01"
                        value={newThreshold.amount}
                        onChange={(e) =>
                          setNewThreshold({
                            ...newThreshold,
                            amount: e.target.value,
                          })
                        }
                        className="mt-1 w-28 rounded border border-slate-300 px-2 py-1 text-sm"
                      />
                    </div>
                    <button
                      type="button"
                      onClick={addThreshold}
                      className="rounded border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-100"
                    >
                      Add threshold
                    </button>
                  </div>
                </div>
              ) : null}
              {custom.unit === "percent" ? (
                <div>
                  <label
                    htmlFor={`${idPrefix}-penalty-base`}
                    className={labelClass}
                  >
                    Percentage calculated against
                  </label>
                  <select
                    id={`${idPrefix}-penalty-base`}
                    value={custom.percentBase}
                    onChange={(e) =>
                      setCustom({
                        percentBase: e.target.value as LatePenaltyBase,
                      })
                    }
                    className={inputClass}
                  >
                    <option value="earned">Student's earned points</option>
                    <option value="possible">Assignment's total possible points</option>
                  </select>
                  <p className={helpClass}>
                    Percent penalties can be measured against what the student
                    earned or the full points possible.
                  </p>
                </div>
              ) : null}
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label
                    htmlFor={`${idPrefix}-penalty-max`}
                    className={labelClass}
                  >
                    Maximum total penalty
                  </label>
                  <div className="mt-1 flex items-center gap-2">
                    <input
                      id={`${idPrefix}-penalty-max`}
                      type="number"
                      min={0}
                      step="0.01"
                      disabled={custom.maxPenalty === ""}
                      value={custom.maxPenalty}
                      onChange={(e) => setCustom({ maxPenalty: e.target.value })}
                      className="w-full rounded border border-slate-300 px-2 py-1.5 text-sm disabled:bg-slate-100"
                    />
                    <select
                      aria-label="Maximum penalty unit"
                      value={custom.maxPenaltyUnit}
                      onChange={(e) =>
                        setCustom({
                          maxPenaltyUnit: e.target.value as LatePenaltyUnit,
                        })
                      }
                      className="rounded border border-slate-300 px-2 py-1.5 text-sm"
                    >
                      <option value="percent">%</option>
                      <option value="points">Points</option>
                    </select>
                  </div>
                  <label className="mt-1 flex items-center gap-2 text-xs text-slate-600">
                    <input
                      type="checkbox"
                      checked={custom.maxPenalty === ""}
                      onChange={(e) =>
                        setCustom({
                          maxPenalty: e.target.checked ? "" : "10",
                        })
                      }
                    />
                    Unlimited
                  </label>
                  <p className={helpClass}>
                    Caps the total deduction; the penalty can never exceed the
                    earned score.
                  </p>
                </div>
                <div>
                  <label
                    htmlFor={`${idPrefix}-penalty-grace`}
                    className={labelClass}
                  >
                    Grace period (minutes)
                  </label>
                  <input
                    id={`${idPrefix}-penalty-grace`}
                    type="number"
                    min={0}
                    step={1}
                    value={custom.graceMinutes}
                    onChange={(e) =>
                      setCustom({ graceMinutes: e.target.value })
                    }
                    className={inputClass}
                  />
                  <p className={helpClass}>
                    Submissions received within this many minutes after the due
                    date incur no penalty.
                  </p>
                </div>
              </div>
            </div>
          ) : null}
        </>
      ) : null}
    </fieldset>
  );
}
