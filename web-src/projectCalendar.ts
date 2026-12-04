// Overview calendar: a rolling 28-day grid (4 weeks, Monday of the current week
// first) of projects by their user-set target_date. target_date is a plain
// YYYY-MM-DD calendar date; it is compared as a string and never converted
// through a timestamp, so no zone can move a card to another day. "Today" is
// the deployment's local date (Asia/Shanghai). Read-only projection: nothing
// here writes or derives a date from Work titles, activity, or deliveries.
import {displayProjectStatus, type ProjectStatus} from './projectStatus.ts';

export const DEPLOYMENT_TIMEZONE = 'Asia/Shanghai';
export const CALENDAR_DAYS = 28;

const DATE_RE = /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/;

export function isTargetDate(value: unknown): value is string {
  if (typeof value !== 'string' || !DATE_RE.test(value)) return false;
  const [y, m, d] = value.split('-').map(Number);
  const dt = utcOf(value);
  return y >= 1 && dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d;
}

// Calendar date of an instant in the given zone, as YYYY-MM-DD.
export function dateInZone(instant: Date | number, timeZone: string = DEPLOYMENT_TIMEZONE): string {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone, year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(typeof instant === 'number' ? new Date(instant) : instant);
  const get = (type: string) => parts.find((p) => p.type === type)?.value || '';
  return `${get('year')}-${get('month')}-${get('day')}`;
}

// Date-only arithmetic on YYYY-MM-DD via UTC, which has no offset to apply.
function utcOf(ymd: string): Date {
  const [y, m, d] = ymd.split('-').map(Number);
  const result = new Date(0);
  result.setUTCFullYear(y, m - 1, d);
  return result;
}

export function addDays(ymd: string, days: number): string {
  const dt = utcOf(ymd);
  dt.setUTCDate(dt.getUTCDate() + days);
  return dt.toISOString().slice(0, 10);
}

// 0 = Monday ... 6 = Sunday.
export function mondayIndex(ymd: string): number {
  return (utcOf(ymd).getUTCDay() + 6) % 7;
}

export function calendarDays(today: string): string[] {
  const start = addDays(today, -mondayIndex(today));
  return Array.from({length: CALENDAR_DAYS}, (_, i) => addDays(start, i));
}

export interface CalendarCard<T> {
  project: T;
  status: ProjectStatus;
}

export interface CalendarDay<T> {
  date: string;
  today: boolean;
  cards: CalendarCard<T>[];
}

export interface CalendarProject {
  id: string;
  title?: string;
  status?: string | null;
  target_date?: string | null;
}

// Projects with a valid target_date inside the window, placed on that day, each
// labelled with its CURRENT status (missing reads as 进行中). Projects without a
// date are left out; there is no unscheduled lane.
export function calendarGrid<T extends CalendarProject>(projects: readonly T[], today: string): CalendarDay<T>[] {
  const days = calendarDays(today);
  const byDate = new Map<string, CalendarCard<T>[]>();
  for (const project of projects) {
    const date = project.target_date;
    if (!isTargetDate(date)) continue;
    const cards = byDate.get(date) || [];
    cards.push({project, status: displayProjectStatus(project)});
    byDate.set(date, cards);
  }
  return days.map((date) => ({date, today: date === today, cards: byDate.get(date) || []}));
}
