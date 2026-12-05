import { api } from "./api";
import type { Artifact, CalendarEvent, Routine, Work } from "./types";

export interface CalendarRow {
  key: string;
  id?: string;
  detail_key?: string;
  type: string;
  title: string;
  status: string;
  date?: string | null;
  time?: string;
  date_basis?: string;
  owner?: string;
  owner_bot_id?: string;
  parent?: string | null;
  child_count?: number;
  unread?: boolean;
  notification_ids?: string[];
  count?: number;
  states?: Record<string, number>;
  routine_id?: string;
  scheduled_for?: number;
  slot_count?: number;
  started_work_count?: number;
  coalesced_count?: number;
  preview_count?: number;
  description?: string;
  reason?: string;
  work?: Work;
  routine?: Routine;
  event?: CalendarEvent;
  task_ids?: string[];
  artifacts?: Artifact[];
  occurrence_key?: string;
  recovery_required?: boolean;
  actual_started?: number;
  last_execution_ended?: number;
  stopping?: boolean;
  continued_from?: string;
  work_states?: Record<string, number>;
  unread_count?: number;
  last_status?: string;
  can_stop?: boolean;
  can_continue?: boolean;
  exchanges?: {
    id: string;
    source_name?: string;
    target_name?: string;
    status?: string;
    summary?: string;
    request?: string;
    created?: number;
  }[];
  status_history?: {
    time: number;
    from: string;
    to: string;
    reason?: string;
  }[];
}
export interface CalendarPage {
  snapshot: string;
  as_of: number;
  today: string;
  timezone: string;
  from: string;
  to: string;
  complete: boolean;
  preview_complete: boolean;
  total: number;
  offset: number;
  next_offset: number | null;
  items: CalendarRow[];
  item?: CalendarRow;
  summary: Record<string, { work_count: number; plan_count: number }>;
  days: Record<
    string,
    { entries: number; slots: number; states: Record<string, number> }
  >;
}
export function readCalendar(
  params: Record<string, string | number>,
): Promise<CalendarPage> {
  return api<CalendarPage>(
    "work-calendar?" +
      new URLSearchParams(
        Object.entries(params).map(([k, v]) => [k, String(v)]),
      ),
  );
}
export async function readCalendarAll(params: Record<string, string | number>) {
  let page = await readCalendar({ ...params, limit: 500 });
  const first = page,
    items = [...page.items];
  while (page.next_offset !== null) {
    page = await readCalendar({
      ...params,
      snapshot: first.snapshot,
      offset: page.next_offset,
      limit: 500,
    });
    items.push(...page.items);
  }
  return { ...first, items, next_offset: null };
}
export const stateLabels: Record<string, [string, string]> = {
  delivered: ["已交付", "Delivered"],
  failed: ["失败", "Failed"],
  cancelled: ["已取消", "Cancelled"],
  linked: ["已转交", "Linked"],
  archived: ["已归档", "Archived"],
  attention: ["需处理", "Needs attention"],
  blocked: ["受阻", "Blocked"],
  unknown: ["待核验", "Unconfirmed"],
  running: ["执行中", "Running"],
  queued: ["排队中", "Queued"],
  waiting: ["等待协作", "Waiting for dependencies"],
  ready: ["待继续", "Ready to continue"],
  planned: ["预计执行", "Planned"],
  overdue: ["尚未触发／待核验", "Not triggered / unconfirmed"],
  coalesced: ["未另开工作", "Coalesced"],
  approval: ["待批准", "Awaiting approval"],
  enabled: ["已启用", "Enabled"],
  paused: ["已暂停", "Paused"],
  ended: ["已结束", "Ended"],
  event: ["日程", "Event"],
  target: ["项目目标日", "Project target"],
  unrecorded: ["当日状态未记录", "State not recorded for this date"],
  进行中: ["进行中", "In progress"],
  暂停: ["暂停", "Paused"],
  阻塞: ["阻塞", "Blocked"],
  完成: ["完成", "Completed"],
  归档: ["归档", "Archived"],
};
