const LOCAL_PATTERN = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/;
const formatters = new Map<string, Intl.DateTimeFormat>();

const ZONE_NAME = /^(?:UTC|[A-Za-z]+(?:\/[A-Za-z0-9_+-]+)+)$/;

export function isValidTimeZone(zone: string): boolean {
  if (!zone || zone.length > 64 || !ZONE_NAME.test(zone)) return false;
  try {
    formatter(zone);
    return true;
  } catch {
    return false;
  }
}

function formatter(zone: string) {
  let format = formatters.get(zone);
  if (!format) {
    format = new Intl.DateTimeFormat("en-US", {
      timeZone: zone,
      hourCycle: "h23",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
    formatters.set(zone, format);
  }
  return format;
}

function wallClockMs(instant: number, zone: string): number {
  const field = { year: 0, month: 0, day: 0, hour: 0, minute: 0, second: 0 };
  for (const part of formatter(zone).formatToParts(instant)) {
    if (part.type in field) field[part.type as keyof typeof field] = Number(part.value);
  }
  return Date.UTC(field.year, field.month - 1, field.day, field.hour, field.minute, field.second);
}

export function zoneOffsetMs(instant: number, zone: string): number {
  return wallClockMs(Math.floor(instant / 1000) * 1000, zone) - Math.floor(instant / 1000) * 1000;
}

export function toLocal(instant: Date | number | string, zone: string): string {
  const ms = new Date(instant).getTime();
  return new Date(wallClockMs(ms, zone)).toISOString().slice(0, 16);
}

export type LocalResolution =
  | { kind: "exact"; instant: Date }
  | { kind: "ambiguous"; earlier: Date; later: Date }
  | { kind: "nonexistent" }
  | { kind: "invalid" };

export function resolveLocal(local: string, zone: string): LocalResolution {
  const match = LOCAL_PATTERN.exec(local);
  if (!match || !isValidTimeZone(zone)) return { kind: "invalid" };
  const [year = 0, month = 1, day = 1, hour = 0, minute = 0] = match.slice(1).map(Number);
  const wall = Date.UTC(year, month - 1, day, hour, minute);
  if (new Date(wall).toISOString().slice(0, 16) !== local) return { kind: "invalid" };

  const day2 = 2 * 24 * 60 * 60 * 1000;
  const offsets = new Set([zoneOffsetMs(wall - day2, zone), zoneOffsetMs(wall, zone), zoneOffsetMs(wall + day2, zone)]);
  const instants = [...offsets]
    .map((offset) => wall - offset)
    .filter((instant) => wallClockMs(instant, zone) === wall)
    .sort((a, b) => a - b);
  const [earliest, ...rest] = [...new Set(instants)];

  if (earliest === undefined) return { kind: "nonexistent" };
  const latest = rest.at(-1);
  if (latest === undefined) return { kind: "exact", instant: new Date(earliest) };
  return { kind: "ambiguous", earlier: new Date(earliest), later: new Date(latest) };
}

export function addDays(date: string, days: number): string {
  const [year = 0, month = 1, day = 1] = date.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day + days)).toISOString().slice(0, 10);
}

export function startOfWeek(date: string): string {
  const [year = 0, month = 1, day = 1] = date.split("-").map(Number);
  const weekday = (new Date(Date.UTC(year, month - 1, day)).getUTCDay() + 6) % 7;
  return addDays(date, -weekday);
}

export function startInstant(local: string, zone: string): Date {
  const resolution = resolveLocal(local, zone);
  if (resolution.kind === "exact") return resolution.instant;
  if (resolution.kind === "ambiguous") return resolution.earlier;
  if (resolution.kind === "nonexistent") return startInstant(`${local.slice(0, 11)}${String(Number(local.slice(11, 13)) + 1).padStart(2, "0")}:00`, zone);
  throw new Error(`Invalid local time ${local} in ${zone}`);
}

export function movedLocalTime(dueAt: string, ownZone: string, day: string, viewZone: string): string {
  const time = toLocal(dueAt, viewZone).slice(11);
  return toLocal(startInstant(`${day}T${time}`, viewZone), ownZone);
}

export function browserTimeZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

export function timeZoneOptions(extra: readonly string[] = []): string[] {
  const common = ["UTC", "Africa/Casablanca", "Europe/London", "Europe/Paris", "America/New_York", "America/Los_Angeles", "Asia/Dubai", "Asia/Tokyo"];
  return [...new Set([browserTimeZone(), ...extra, ...common])].filter(isValidTimeZone);
}
