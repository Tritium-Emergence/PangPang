// Monday-first month calendar of projects by their user-set target_date, a plain
// YYYY-MM-DD calendar date; it is compared as a string and never converted
// through a timestamp, so no zone can move a card to another day. "Today" is
// the deployment's local date (Asia/Shanghai). Read-only projection: nothing
// here writes or derives a date from Work titles, activity, or deliveries.
import {displayProjectStatus, type ProjectStatus} from './projectStatus.ts';
import type {CalendarEvent} from './types';

export const DEPLOYMENT_TIMEZONE = 'Asia/Shanghai';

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
  return dt.getUTCFullYear() >= 1 && dt.getUTCFullYear() <= 9999 ? dt.toISOString().slice(0, 10) : '';
}

export function isCalendarMonth(value: string): boolean {
  return /^[0-9]{4}-[0-9]{2}$/.test(value) && isTargetDate(value + '-01');
}

export function addMonths(month: string, count: number): string {
  if (!isCalendarMonth(month)) return '';
  const dt = utcOf(month + '-01');
  dt.setUTCMonth(dt.getUTCMonth() + count);
  return dt.getUTCFullYear() >= 1 && dt.getUTCFullYear() <= 9999 ? dt.toISOString().slice(0, 7) : '';
}

export function dateLabel(date: string, locale: string, monthOnly = false): string {
  return new Intl.DateTimeFormat(locale, {timeZone: 'UTC', year: 'numeric', month: 'long',
    ...(monthOnly ? {} : {day: 'numeric', weekday: 'long'} as const),
  }).format(utcOf(date));
}

// 0 = Monday ... 6 = Sunday.
export function mondayIndex(ymd: string): number {
  return (utcOf(ymd).getUTCDay() + 6) % 7;
}

export function calendarDays(month: string): string[] {
  if (!isCalendarMonth(month)) return [];
  const first = month + '-01';
  const offset = mondayIndex(first);
  const last = utcOf(first);
  last.setUTCMonth(last.getUTCMonth() + 1, 0);
  const length = Math.ceil((offset + last.getUTCDate()) / 7) * 7;
  return Array.from({length}, (_, i) => addDays(first, i - offset));
}

export function eventsOnDay(events: readonly CalendarEvent[], date: string): CalendarEvent[] {
  if (!date) return [];
  return events.filter(event => event.all_day ? event.start <= date && event.end >= date
    : event.start < date + 'T24:00' && event.end > date + 'T00:00')
    .sort((a, b) => Number(b.all_day) - Number(a.all_day) || a.start.localeCompare(b.start) || a.id.localeCompare(b.id));
}

export interface CalendarCard<T> {
  project: T;
  status: ProjectStatus;
}

export interface CalendarDay<T> {
  date: string;
  today: boolean;
  inMonth: boolean;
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
export function calendarGrid<T extends CalendarProject>(projects: readonly T[], today: string, month = today.slice(0, 7)): CalendarDay<T>[] {
  const days = calendarDays(month);
  const byDate = new Map<string, CalendarCard<T>[]>();
  for (const project of projects) {
    const date = project.target_date;
    if (!isTargetDate(date)) continue;
    const cards = byDate.get(date) || [];
    cards.push({project, status: displayProjectStatus(project)});
    byDate.set(date, cards);
  }
  return days.map((date) => ({date, today: date === today, inMonth: date.startsWith(month), cards: byDate.get(date) || []}));
}
