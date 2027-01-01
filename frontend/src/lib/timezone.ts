/**
 * Timezone-aware helpers for ``datetime-local`` inputs.
 *
 * LMS displays assignment availability dates in the course timezone,
 * which may differ from the instructor's browser timezone. These helpers
 * render/parse wall times in an explicit IANA zone (falling back to the
 * browser zone when unset or invalid) so prefilled LMS dates round-trip
 * to the same instant.
 */

const wallFormatters = new Map<string, Intl.DateTimeFormat>();

function formatterFor(timeZone: string | null | undefined): Intl.DateTimeFormat | null {
  if (!timeZone) return null;
  let fmt = wallFormatters.get(timeZone);
  if (!fmt) {
    try {
      fmt = new Intl.DateTimeFormat("en-CA", {
        timeZone,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23",
      });
    } catch {
      return null;
    }
    wallFormatters.set(timeZone, fmt);
  }
  return fmt;
}

function pad(n: number): string {
  return String(n).padStart(2, "0");
}

/** Wall-clock parts of ``date`` in ``timeZone`` (or browser zone if unset). */
function wallParts(
  date: Date,
  timeZone: string | null | undefined,
): { year: number; month: number; day: number; hour: number; minute: number } {
  const fmt = formatterFor(timeZone);
  if (!fmt) {
    return {
      year: date.getFullYear(),
      month: date.getMonth() + 1,
      day: date.getDate(),
      hour: date.getHours(),
      minute: date.getMinutes(),
    };
  }
  const parts: Record<string, number> = {};
  for (const p of fmt.formatToParts(date)) {
    if (p.type !== "literal") parts[p.type] = Number(p.value);
  }
  return {
    year: parts.year,
    month: parts.month,
    day: parts.day,
    hour: parts.hour === 24 ? 0 : parts.hour,
    minute: parts.minute,
  };
}

function wallToUtcMs(w: {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
}): number {
  return Date.UTC(w.year, w.month - 1, w.day, w.hour, w.minute);
}

/** Format an ISO instant as ``YYYY-MM-DDTHH:mm`` in ``timeZone``. */
export function formatInTimeZone(iso: string, timeZone?: string | null): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const w = wallParts(d, timeZone);
  return `${w.year}-${pad(w.month)}-${pad(w.day)}T${pad(w.hour)}:${pad(w.minute)}`;
}

const displayFormatters = new Map<string, Intl.DateTimeFormat>();

/**
 * Locale date-time string for an ISO instant in ``timeZone`` — the
 * ``toLocaleString`` equivalent pinned to a zone (course/LMS timezone).
 * Falls back to browser-local formatting when the zone is unset/invalid.
 */
export function formatDateTimeInTimeZone(
  iso: string,
  timeZone?: string | null,
): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  if (!timeZone) return d.toLocaleString();
  let fmt = displayFormatters.get(timeZone);
  if (!fmt) {
    try {
      fmt = new Intl.DateTimeFormat(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
        timeZone,
      });
    } catch {
      return d.toLocaleString();
    }
    displayFormatters.set(timeZone, fmt);
  }
  return fmt.format(d);
}

/** Browser-local date-time label for technical operational events. The
 * suffix prevents these machine/job times from being mistaken for the
 * course/LMS timezone used by deadlines and assessment workflow times. */
export function formatLocalDateTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return `${d.toLocaleString()} local`;
}

/** Browser-local time-of-day label for technical operational events. */
export function formatLocalTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return `${d.toLocaleTimeString()} local`;
}

export function formatElapsedTime(startIso: string, endIso: string): string {
  const start = new Date(startIso).getTime();
  const end = new Date(endIso).getTime();
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return "";
  const totalSeconds = Math.round((end - start) / 1000);
  const units: [number, string][] = [
    [86_400, "day"],
    [3_600, "hour"],
    [60, "minute"],
    [1, "second"],
  ];
  const parts: string[] = [];
  let remaining = totalSeconds;
  for (const [unitSeconds, label] of units) {
    const value = Math.floor(remaining / unitSeconds);
    if (value > 0) {
      parts.push(`${value} ${label}${value === 1 ? "" : "s"}`);
      remaining -= value * unitSeconds;
    }
  }
  return parts.length === 0 ? "0 seconds" : parts.join(" ");
}

/**
 * Parse a ``datetime-local`` value as wall time in ``timeZone`` and return
 * an ISO instant. Two-pass offset resolution handles DST boundaries; falls
 * back to browser-local parsing when the zone is unset/invalid.
 */
export function parseInTimeZone(
  value: string,
  timeZone?: string | null,
): string | null {
  if (!value) return null;
  if (!formatterFor(timeZone)) {
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? null : d.toISOString();
  }
  const [datePart, timePart] = value.split("T");
  const [year, month, day] = datePart.split("-").map(Number);
  const [hour, minute] = (timePart ?? "0:0").split(":").map(Number);
  if ([year, month, day, hour, minute].some((n) => !Number.isFinite(n))) return null;
  const wallUtc = wallToUtcMs({ year, month, day, hour, minute });
  // First guess treats the wall time as UTC, then measures the zone offset
  // at that instant; a second pass corrects offsets that differ across a
  // DST transition near the target wall time.
  let instant = wallUtc;
  for (let i = 0; i < 2; i += 1) {
    const w = wallParts(new Date(instant), timeZone);
    instant = wallUtc - (wallToUtcMs(w) - instant);
  }
  return new Date(instant).toISOString();
}
