import { createContext, useContext, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { Store } from "../store";
import type { Artifact, CalendarEvent, Routine, Task } from "../types";
import { api, ApiError } from "../api";
import {
  addDays,
  addMonths,
  calendarDays,
  dateInZone,
  dateLabel,
  mondayIndex,
} from "../projectCalendar";
import {
  readCalendar,
  readCalendarAll,
  stateLabels,
  type CalendarPage,
  type CalendarRow,
} from "../workCalendar";
import { friendlyError, checkpointView, exchangeLabel } from "../display";
import { CalendarEventEditor } from "./CalendarEventEditor";
import { Modal } from "./Modal";
import { RoutineCard, TaskPanel, Act } from "./WorkActions";
import { FileChip } from "./FileChip";
import { FileInspector } from "./FileInspector";
import { Facts } from "./Facts";
import { ProjectStatusControl } from "./OverviewPanel";
import { displayProjectStatus } from "../projectStatus";
import { progressPhaseText } from "../pure";
import { ExecutionDetails } from "./ExecutionOptions";

function dateTime(stamp?: number | null) {
  return stamp == null
    ? "—"
    : new Date(stamp * 1000).toLocaleString(document.documentElement.lang, {
        timeZone: "Asia/Shanghai",
        hour12: false,
      });
}

const CalendarBusy = createContext(false);
const CalendarReload = createContext<() => void>(() => {});

function useWords() {
  const { i18n } = useTranslation();
  const en = i18n.resolvedLanguage?.startsWith("en") ?? false;
  return (zh: string, english: string) => (en ? english : zh);
}
function State({ row }: { row: CalendarRow }) {
  const word = useWords(),
    pair = stateLabels[row.status];
  return (
    <span className="wc-state" data-state={row.status}>
      {pair ? word(...pair) : row.status}
      {row.unread ? (
        <span className="wc-unread"> · {word("未读", "Unread")}</span>
      ) : null}
    </span>
  );
}
function Row({
  row,
  open,
  prefix,
}: {
  row: CalendarRow;
  open: (r: CalendarRow) => void;
  prefix?: string;
}) {
  const word = useWords();
  return (
    <div className="wc-row" data-calendar-row={row.key}>
      <span className="wc-when">{prefix || row.time || row.date || "—"}</span>
      <div className="wc-row-name">
        <button
          type="button"
          data-work-open={row.key}
          disabled={useContext(CalendarBusy)}
          onClick={() => open(row)}
        >
          {row.title}
        </button>
        {row.type === "history" ? (
          <span className="text-xs text-muted">
            {" "}
            · {row.count} {word("条记录", "records")}
          </span>
        ) : null}
        {row.owner ? <p className="text-xs text-muted">{row.owner}</p> : null}
        {row.last_status ? (
          <p className="text-xs text-muted">
            {word("最近一次：", "Latest: ")}
            {stateLabels[row.last_status]
              ? word(...stateLabels[row.last_status])
              : row.last_status}
          </p>
        ) : null}
        {Object.keys(row.work_states || {}).length ? (
          <p className="wc-row-summary">
            {Object.entries(row.work_states!).map(([state, count]) => (
              <span key={state}>
                {stateLabels[state] ? word(...stateLabels[state]) : state}{" "}
                {count}
              </span>
            ))}
            {row.unread_count ? (
              <span>
                {word("未读", "Unread")} {row.unread_count}
              </span>
            ) : null}
          </p>
        ) : null}
        {row.continued_from ? (
          <p className="text-xs text-muted">↳ {row.continued_from}</p>
        ) : null}
        {row.recovery_required ? (
          <p className="wc-warning">
            {word("执行器仍待核验", "Executor still requires verification")}
          </p>
        ) : null}
        {row.stopping ? (
          <p className="wc-warning">
            {word("停止待确认", "Stop pending confirmation")}
          </p>
        ) : null}
      </div>
      <State row={row} />
    </div>
  );
}
function PagedRows({
  snapshot,
  mode,
  itemKey,
  focus,
  open,
  locate,
}: {
  snapshot: string;
  mode: string;
  itemKey?: string;
  focus?: string;
  open: (r: CalendarRow) => void;
  locate?: string;
}) {
  const word = useWords();
  const reload = useContext(CalendarReload);
  const [page, setPage] = useState<CalendarPage | null>(null),
    [requestedOffset, setOffset] = useState<number | null>(null),
    [error, setError] = useState("");
  const list = useRef<HTMLDivElement>(null);
  const busy = useContext(CalendarBusy);
  const pendingFocus = useRef(locate);
  useEffect(() => {
    setOffset(null);
    setPage(null);
    pendingFocus.current = locate;
  }, [snapshot, itemKey, focus, locate]);
  useEffect(() => {
    let live = true;
    setError("");
    readCalendar({
      snapshot,
      mode,
      limit: 50,
      offset: requestedOffset ?? 0,
      ...(itemKey ? { key: itemKey } : {}),
      ...(focus ? { focus } : {}),
      ...(locate && requestedOffset === null ? { locate } : {}),
    })
      .then((p) => {
        if (live) setPage(p);
      })
      .catch((e) => {
        if (live) setError(friendlyError(e));
      });
    return () => {
      live = false;
    };
  }, [snapshot, mode, itemKey, focus, requestedOffset, locate]);
  // Wait for the requested rows to commit and become actionable. A timer
  // can fire before React mounts the row, or focus an unrelated dialog row.
  useEffect(() => {
    if (!page || busy || !list.current || !pendingFocus.current) return;
    const button = Array.from(list.current.querySelectorAll<HTMLButtonElement>("[data-work-open]"))
      .find((b) => b.dataset.workOpen === pendingFocus.current);
    pendingFocus.current = undefined;
    button?.focus();
    button?.scrollIntoView({ block: "nearest" });
  }, [page, busy]);
  const offset = page?.offset ?? 0;
  if (error)
    return (
      <p role="alert">
        {error} <button onClick={reload}>{word("重新读取", "Reload")}</button>
      </p>
    );
  return (
    <div className="wc-page" ref={list}>
      {page?.items.map((r) => (
        <Row
          key={r.key}
          row={r}
          open={open}
          prefix={r.time || r.date || undefined}
        />
      ))}
      {page?.total === 0 ? (
        <p className="wc-empty">{word("没有此类事项", "No items")}</p>
      ) : null}
      {page && page.total > 50 ? (
        <div className="wc-actions">
          <button
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - 50))}
          >
            {word("上一页", "Previous")}
          </button>
          <span>
            {offset + 1}–{Math.min(offset + 50, page.total)} / {page.total}
          </span>
          <button
            disabled={page.next_offset === null}
            onClick={() => setOffset(page.next_offset!)}
          >
            {word("下一页", "Next")}
          </button>
        </div>
      ) : null}
    </div>
  );
}
function TreeRow({
  row,
  snapshot,
  open,
  depth = 0,
}: {
  row: CalendarRow;
  snapshot: string;
  open: (r: CalendarRow) => void;
  depth?: number;
}) {
  const reload = useContext(CalendarReload);
  const [expanded, setExpanded] = useState(false),
    [children, setChildren] = useState<CalendarRow[]>([]),
    [next, setNext] = useState<number | null>(0),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const word = useWords();
  const sequence = useRef(0);
  useEffect(() => {
    setChildren([]);
    setNext(0);
    setExpanded(false);
    setError("");
    setBusy(false);
    return () => {
      sequence.current++;
    };
  }, [snapshot, row.key]);
  const load = async () => {
    if (busy || next === null) return;
    const seq = ++sequence.current;
    setBusy(true);
    try {
      const p = await readCalendar({
        snapshot,
        mode: "children",
        key: row.key,
        offset: next,
        limit: 50,
      });
      if (seq !== sequence.current) return;
      setChildren((c) => [...c, ...p.items]);
      setNext(p.next_offset);
    } catch (e) {
      if (seq === sequence.current) setError(friendlyError(e));
    } finally {
      if (seq === sequence.current) setBusy(false);
    }
  };
  return (
    <div className="wc-tree">
      <div className="wc-tree-line">
        {row.child_count && depth < 20 ? (
          <button
            type="button"
            className="wc-expand"
            aria-expanded={expanded}
            aria-label={word("展开 ", "Expand ") + row.title}
            onClick={() => {
              setExpanded(!expanded);
              if (!expanded && next === 0) void load();
            }}
          >
            {expanded ? "▾" : "▸"}
          </button>
        ) : (
          <span className="wc-expand">·</span>
        )}
        <Row row={row} open={open} />
      </div>
      {expanded ? (
        <div className="wc-tree-children">
          {children.map((r) => (
            <TreeRow
              key={r.key}
              row={r}
              snapshot={snapshot}
              open={open}
              depth={depth + 1}
            />
          ))}
          {error ? (
            <p role="alert">
              {error}{" "}
              <button onClick={reload}>{word("重新读取", "Reload")}</button>
            </p>
          ) : null}
          {next !== null ? (
            <button disabled={busy} onClick={() => void load()}>
              {word("加载更多", "Load more")}
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

export function WorkCalendar({ store, routineTarget, onLocated }: {
  store: Store; routineTarget?: string; onLocated: () => void;
}) {
  const word = useWords(),
    { i18n, t } = useTranslation();
  const [today, setToday] = useState(() => dateInZone(Date.now())),
    [selected, setSelectedDate] = useState(today),
    [anchor, setAnchor] = useState(today);
  const [view, setView] = useState<"date" | "work">("date"),
    [span, setSpan] = useState<"week" | "month">("week");
  const [type, setType] = useState("all"),
    [status, setStatus] = useState("all"),
    [focus, setFocus] = useState<string | null>(null);
  const [data, setData] = useState<CalendarPage | null>(null),
    [roots, setRoots] = useState<CalendarPage | null>(null),
    [projects, setProjects] = useState<CalendarRow[]>([]);
  const [offset, setOffset] = useState(0),
    [refresh, setRefresh] = useState(0),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [detail, setDetail] = useState<CalendarRow | null>(null),
    [detailError, setDetailError] = useState("");
  const [preview, setPreview] = useState<Artifact | null>(null);
  const [eventEditor, setEventEditor] = useState<{
    date: string;
    event?: CalendarEvent;
  } | null>(null);
  const [routineEditor, setRoutineEditor] = useState<Routine | "new" | null>(
    null,
  );
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [locatedRun, setLocatedRun] = useState<{
    group: string;
    key: string;
    generation: number;
  } | null>(null);
  const [progress, setProgress] = useState<CalendarRow[]>([]);
  const [back, setBack] = useState<{
    view: "date" | "work";
    type: string;
    status: string;
    selected: string;
    anchor: string;
    focus: string | null;
  } | null>(null);
  const request = useRef(0),
    settledRequest = useRef(0),
    detailRequest = useRef(0),
    locateRequest = useRef(0),
    focusTarget = useRef<string | null>(null);
  const routineNavigation = useRef<{ id: string; after: number } | null>(null);
  const dates =
    span === "month"
      ? calendarDays(anchor.slice(0, 7))
      : Array.from({ length: 7 }, (_, i) =>
          addDays(anchor, i - mondayIndex(anchor)),
        );
  const from = dates[0],
    to = dates[dates.length - 1];
  // Existing store invalidations make freshness visible. Browsing an immutable
  // page is stable; refresh is explicit rather than resetting pagination on SSE.
  const [stale, setStale] = useState(false),
    previousSnapshot = useRef(store.snapshot);
  useEffect(() => {
    if (previousSnapshot.current !== store.snapshot) {
      setStale(true);
      previousSnapshot.current = store.snapshot;
    }
  }, [store.snapshot]);
  useEffect(() => {
    const timer = window.setInterval(
      () => setToday(dateInZone(Date.now())),
      60000,
    );
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    let live = true;
    setProgress([]);
    if (data)
      readCalendarAll({
        snapshot: data.snapshot,
        mode: "progress",
        day: selected,
      })
        .then((p) => {
          if (live) setProgress(p.items);
        })
        .catch((e) => {
          if (live) setError(friendlyError(e));
        });
    return () => {
      live = false;
    };
  }, [data?.snapshot, selected]);
  useEffect(() => {
    detailRequest.current++;
    setDetail(null);
    const seq = ++request.current;
    setBusy(true);
    setError("");
    setOffset(0);
    readCalendarAll({
      from,
      to,
      timezone: "Asia/Shanghai",
      mode: "calendar",
      type,
      status,
    })
      .then(async (result) => {
        const [rootPage, projectPage] = await Promise.all([
          readCalendar({
            snapshot: result.snapshot,
            mode: "roots",
            type,
            status,
            limit: 50,
          }),
          readCalendarAll({
            snapshot: result.snapshot,
            mode: "roots",
            type: "project",
          }),
        ]);
        if (seq !== request.current) return;
        setData(result);
        setRoots(rootPage);
        setProjects(projectPage.items);
        setStale(false);
      })
      .catch((e) => {
        if (seq === request.current) setError(friendlyError(e));
      })
      .finally(() => {
        if (seq === request.current) {
          settledRequest.current = seq;
          setBusy(false);
        }
      });
    return () => {
      request.current++;
    };
  }, [from, to, type, status, refresh]);
  useEffect(() => {
    if (!focusTarget.current || busy) return;
    const target = Array.from(
      document.querySelectorAll<HTMLButtonElement>("[data-work-open]"),
    ).find((b) => b.dataset.workOpen === focusTarget.current);
    if (target) {
      target.focus();
      focusTarget.current = null;
    }
  }, [data, busy, selected]);
  const closeDetail = () => {
    detailRequest.current++;
    setDetail(null);
  };
  const reload = () => {
    request.current++;
    setBusy(true);
    closeDetail();
    setDetailError("");
    setError("");
    setExpanded(new Set());
    setRefresh((n) => n + 1);
  };
  const actionStore = {
    ...store,
    refresh: async (...args: Parameters<Store["refresh"]>) => {
      await store.refresh(...args);
      reload();
    },
  };
  const open = async (row: CalendarRow) => {
    if (row.type === "group") {
      setSelectedDate(row.date!);
      setExpanded((s) => {
        const n = new Set(s);
        n.has(row.key) ? n.delete(row.key) : n.add(row.key);
        return n;
      });
      return;
    }
    await openDetail(row.detail_key || row.key);
  };
  const openDetail = async (key: string, pendingId?: string) => {
    if (!data || busy) return;
    const seq = ++detailRequest.current;
    setDetailError("");
    try {
      const result = await readCalendar({
        snapshot: data.snapshot,
        mode: "detail",
        key,
      });
      if (seq !== detailRequest.current) return;
      if (pendingId && (result.item?.routine?.id !== pendingId || result.item.routine.approval_state !== "pending")) {
        store.setNotice(t("attention2.changed"));
        return;
      }
      setDetail(result.item!);
    } catch (e) {
      if (seq === detailRequest.current) setDetailError(friendlyError(e));
    }
  };
  useEffect(() => {
    if (!routineTarget) return;
    // Inbox state can be newer than the immutable page. Keep the target until
    // a read started for this navigation and its detail lookup have completed.
    routineNavigation.current = { id: routineTarget, after: request.current };
    reload();
    return () => {
      routineNavigation.current = null;
      detailRequest.current++;
    };
  }, [routineTarget]);
  useEffect(() => {
    const navigation = routineNavigation.current;
    if (!routineTarget || navigation?.id !== routineTarget || busy ||
        settledRequest.current <= navigation.after || (!data && !error)) return;
    if (error || !store.snapshot?.routines.some(r => r.id === routineTarget && r.approval_state === "pending")) {
      routineNavigation.current = null;
      store.setNotice(error || t("attention2.changed"));
      onLocated();
      return;
    }
    void openDetail("routine:" + routineTarget, routineTarget).finally(() => {
      if (routineNavigation.current !== navigation) return;
      routineNavigation.current = null;
      onLocated();
    });
  }, [routineTarget, data, busy, error]);
  const changePage = async (next: number) => {
    if (!data || busy) return;
    const seq = ++request.current;
    setBusy(true);
    try {
      const p = await readCalendar({
        snapshot: data.snapshot,
        mode: "roots",
        type,
        status,
        offset: next,
        limit: 50,
      });
      if (seq !== request.current) return;
      setRoots(p);
      setOffset(next);
    } catch (e) {
      if (seq === request.current) setError(friendlyError(e));
    } finally {
      if (seq === request.current) setBusy(false);
    }
  };
  const navigate = (direction: number) => {
    const next =
      span === "week"
        ? addDays(anchor, 7 * direction)
        : addMonths(anchor.slice(0, 7), direction) + "-01";
    if (next) {
      setAnchor(next);
      setSelectedDate(next);
      setExpanded(new Set());
    }
  };
  const selectDate = (day: string) => {
    setSelectedDate(day);
  };
  const gotoConversation = (row: CalendarRow, continueWork = false) => {
    if (row.type === "project") store.selectProject(row.id!);
    else if (row.owner_bot_id) {
      store.select(row.owner_bot_id);
      if (continueWork && row.can_continue)
        store.setContinueTarget({ id: row.id!, goal: row.work?.goal || "" });
    }
    store.gotoChat();
  };
  const locate = (row: CalendarRow) => {
    if (!row.date) return;
    setBack({ view, type, status, selected, anchor, focus });
    setFocus(null);
    setType("all");
    setStatus("all");
    setView("date");
    setAnchor(row.date);
    setSelectedDate(row.date);
    closeDetail();
    const occurrence = row.occurrence_key || (row.type === "run" ? row.key : null);
    if ((occurrence || row.type === "history") && row.routine_id) {
      const group = "group:" + row.routine_id + "@" + row.date;
      setExpanded(new Set([group]));
      setLocatedRun(
        occurrence ? { group, key: occurrence, generation: ++locateRequest.current } : null,
      );
    } else focusTarget.current = row.key;
  };
  const agenda = data?.items.filter((r) => r.date === selected) || [];
  const locale = i18n.resolvedLanguage || "zh-CN";
  const renderGroup = (r: CalendarRow) => (
    <div key={r.key}>
      <Row row={r} open={open} />
      {r.type === "group" ? (
        <>
          <p className="wc-group-note">
            {word("调度记录", "Slots")} {r.slot_count} ·{" "}
            {word("实际启动", "Started works")} {r.started_work_count} ·{" "}
            {word("未另开工作", "Coalesced")} {r.coalesced_count}
            {r.preview_count
              ? " · " + word("预计", "Planned") + " " + r.preview_count
              : ""}
          </p>
          <p className="wc-group-note">
            {Object.entries(r.states || {})
              .map(
                ([s, n]) =>
                  (stateLabels[s] ? word(...stateLabels[s]) : s) + " " + n,
              )
              .join(" · ")}{" "}
            <button
              onClick={() =>
                void open({
                  key: r.detail_key!,
                  type: "routine",
                  title: "",
                  status: "",
                })
              }
            >
              {word("计划设置", "Plan settings")}
            </button>
          </p>
          {expanded.has(r.key) && data ? (
            <div className="wc-group-runs">
              <PagedRows
                key={data.snapshot + r.key + (locatedRun?.group === r.key ? locatedRun.generation : "")}
                snapshot={data.snapshot}
                mode="occurrences"
                itemKey={r.key}
                open={open}
                locate={
                  locatedRun?.group === r.key ? locatedRun.key : undefined
                }
              />
            </div>
          ) : null}
        </>
      ) : null}
    </div>
  );
  return (
    <CalendarReload.Provider value={reload}>
      <CalendarBusy.Provider value={busy}>
        <section id="work-calendar" className="work-calendar">
          <header className="wc-heading">
            <div>
              <h2>{word("工作", "Work")}</h2>
              <p>
                {word(
                  "项目进展、例行执行与日程",
                  "Projects, recurring work and events",
                )}
              </p>
            </div>
            <div className="wc-actions">
              <button
                onClick={() => {
                  store.select("bot-main");
                  store.setContinueTarget(null);
                  store.gotoChat();
                }}
              >
                {word("开始工作", "Start work")}
              </button>
              <button onClick={() => setRoutineEditor("new")}>
                {word("预约／例行计划", "Schedule work")}
              </button>
              <button onClick={() => setEventEditor({ date: selected })}>
                ＋ {word("新建日程", "New event")}
              </button>
            </div>
          </header>
          {data ? (
            <>
              <div className="wc-overview">
                {(
                  [
                    ["mine", "待我处理", "Needs you"],
                    ["running", "执行与协作", "In progress"],
                    ["exceptions", "异常待查看", "Exceptions"],
                    ["unread", "未读结果", "Unread results"],
                  ] as const
                ).map(([key, zh, en]) => (
                  <button
                    key={key}
                    aria-pressed={focus === key}
                    onClick={() => setFocus(focus === key ? null : key)}
                  >
                    <span>{word(zh, en)}</span>
                    <strong>{data.summary[key].work_count}</strong>{" "}
                    {word("项工作", "works")}
                    {data.summary[key].plan_count ? (
                      <small>
                        {" "}
                        + {data.summary[key].plan_count}{" "}
                        {word("项计划", "plans")}
                      </small>
                    ) : null}
                  </button>
                ))}
              </div>
              <p className="wc-asof">
                {word(
                  "全部日期 · 按根工作去重，分组可重叠 · 更新于",
                  "All dates · Unique root works, overlapping groups · As of",
                )}{" "}
                {dateTime(data.as_of)}{" "}
                <button disabled={busy} onClick={reload}>
                  {word(
                    stale ? "有更新，刷新" : "刷新",
                    stale ? "Updates available — refresh" : "Refresh",
                  )}
                </button>
              </p>
              {focus ? (
                <section className="wc-focus">
                  <div className="wc-heading">
                    <h3>{word("跨日期事项", "Across all dates")}</h3>
                    <button onClick={() => setFocus(null)}>
                      {word("收起", "Close")}
                    </button>
                  </div>
                  <PagedRows
                    snapshot={data.snapshot}
                    mode="focus"
                    focus={focus}
                    open={open}
                  />
                </section>
              ) : null}
            </>
          ) : null}
          <div className="wc-toolbar">
            <div className="wc-tabs">
              <button
                aria-pressed={view === "date"}
                onClick={() => setView("date")}
              >
                {word("按日期", "By date")}
              </button>
              <button
                aria-pressed={view === "work"}
                onClick={() => setView("work")}
              >
                {word("按工作", "By work")}
              </button>
            </div>
            <div className="wc-actions">
              <select
                aria-label={word("工作类型", "Work type")}
                value={type}
                onChange={(e) => setType(e.target.value)}
              >
                {[
                  ["all", "全部类型", "All types"],
                  ["project", "项目", "Projects"],
                  ["routine", "例行任务", "Routines"],
                  ["work", "单次工作", "Works"],
                  ["event", "日程", "Events"],
                ].map(([v, z, e]) => (
                  <option key={v} value={v}>
                    {word(z, e)}
                  </option>
                ))}
              </select>
              <select
                aria-label={word("包含状态", "Includes state")}
                value={status}
                onChange={(e) => setStatus(e.target.value)}
              >
                <option value="all">{word("全部状态", "All states")}</option>
                {[
                  "planned",
                  "queued",
                  "running",
                  "waiting",
                  "attention",
                  "delivered",
                  "failed",
                  "unknown",
                  "coalesced",
                  "approval",
                  "enabled",
                  "paused",
                  "ended",
                  "cancelled",
                  "blocked",
                  "ready",
                ].map((s) => (
                  <option key={s} value={s}>
                    {word(...stateLabels[s])}
                  </option>
                ))}
              </select>
            </div>
          </div>
          {back ? (
            <button
              className="wc-back"
              onClick={() => {
                setView(back.view);
                setType(back.type);
                setStatus(back.status);
                setSelectedDate(back.selected);
                setAnchor(back.anchor);
                setFocus(back.focus);
                setBack(null);
              }}
            >
              {word(
                "已清除筛选以显示此项 · 返回定位前视图",
                "Filters cleared to show this item · Back to previous view",
              )}
            </button>
          ) : null}
          {busy ? (
            <p role="status">{word("正在读取工作记录…", "Loading work…")}</p>
          ) : null}
          {error || detailError ? (
            <p role="alert">
              {error || detailError}{" "}
              <button onClick={reload}>{word("重新读取", "Reload")}</button>
            </p>
          ) : null}
          {view === "date" ? (
            <>
              <div className="wc-toolbar">
                <div className="wc-actions">
                  <button
                    aria-label={word("上一周期", "Previous period")}
                    onClick={() => navigate(-1)}
                  >
                    ‹
                  </button>
                  <input
                    aria-label={word("选择日期", "Choose date")}
                    type="date"
                    value={anchor}
                    onChange={(e) => {
                      if (e.target.value) {
                        setAnchor(e.target.value);
                        setSelectedDate(e.target.value);
                      }
                    }}
                  />
                  <button
                    aria-label={word("下一周期", "Next period")}
                    onClick={() => navigate(1)}
                  >
                    ›
                  </button>
                  <button
                    onClick={() => {
                      setAnchor(today);
                      setSelectedDate(today);
                    }}
                  >
                    {word("今天", "Today")}
                  </button>
                </div>
                <div className="wc-tabs">
                  <button
                    aria-pressed={span === "week"}
                    onClick={() => setSpan("week")}
                  >
                    {word("周", "Week")}
                  </button>
                  <button
                    aria-pressed={span === "month"}
                    onClick={() => setSpan("month")}
                  >
                    {word("月", "Month")}
                  </button>
                </div>
              </div>
              <div className="wc-weekdays">
                {word("一 二 三 四 五 六 日", "Mon Tue Wed Thu Fri Sat Sun")
                  .split(" ")
                  .map((d) => (
                    <span key={d}>{d}</span>
                  ))}
              </div>
              <div className={"wc-grid " + span}>
                {dates.map((day) => {
                  const rows = data?.items.filter((r) => r.date === day) || [];
                  return (
                    <div
                      key={day}
                      data-calendar-day={day}
                      className={
                        "wc-day " +
                        (selected === day ? "selected " : "") +
                        (day.slice(0, 7) !== anchor.slice(0, 7)
                          ? "outside"
                          : "")
                      }
                    >
                      <button
                        className="wc-date"
                        data-calendar-date={day}
                        aria-label={dateLabel(day, locale)}
                        aria-pressed={selected === day}
                        aria-current={day === today ? "date" : undefined}
                        onKeyDown={(e) => {
                          const delta: Record<string, number> = {
                            ArrowLeft: -1,
                            ArrowRight: 1,
                            ArrowUp: -7,
                            ArrowDown: 7,
                          };
                          if (e.key in delta) {
                            e.preventDefault();
                            const next = addDays(day, delta[e.key]);
                            if (next) {
                              setAnchor(next);
                              setSelectedDate(next);
                              window.setTimeout(
                                () =>
                                  document
                                    .querySelector<HTMLButtonElement>(
                                      '[data-calendar-date="' + next + '"]',
                                    )
                                    ?.focus(),
                                0,
                              );
                            }
                          }
                        }}
                      onClick={(event) => { event.currentTarget.focus(); selectDate(day); }}
                      >
                        <span>{Number(day.slice(8))}</span>
                        {day === today ? (
                          <small>{word("今天", "Today")}</small>
                        ) : null}
                        <small className="wc-mobile-count">
                          {rows.length
                            ? rows.length + " " + word("项", "items")
                            : ""}
                        </small>
                      </button>
                      <div className="wc-chips">
                        {rows.slice(0, 3).map((r) => (
                          <button
                            key={r.key}
                            data-state={r.status}
                            title={r.title}
                            onClick={() => {
                              setSelectedDate(day);
                              void open(r);
                            }}
                          >
                            {r.type === "group"
                              ? "↻ "
                              : r.time
                                ? r.time + " "
                                : ""}
                            {r.title}
                            {r.type === "group"
                              ? " · " + r.count + word("次", " runs")
                              : ""}
                          </button>
                        ))}
                        {rows.length > 3 ? (
                          <button onClick={() => selectDate(day)}>
                            +{rows.length - 3} {word("项", "items")}
                          </button>
                        ) : null}
                      </div>
                    </div>
                  );
                })}
              </div>
              {data && !data.preview_complete ? (
                <p className="wc-warning">
                  {word(
                    "未来预览过密，未全部展开；缩小日期范围后查看。",
                    "Future preview is too dense; narrow the date range.",
                  )}
                </p>
              ) : null}
              <div className="wc-heading wc-agenda-heading">
                <h3>{dateLabel(selected, locale)}</h3>
                <span>Asia/Shanghai</span>
              </div>
              {type === "all" || type === "project" ? (
                <section className="wc-projects">
                  <h4>
                    {word(
                      selected === today
                        ? "持续推进项目 · 当前状态"
                        : "项目进展",
                      selected === today
                        ? "Ongoing projects · Current state"
                        : "Project progress",
                    )}
                  </h4>
                  {selected <= today ? (
                    progress
                      .filter((p) => !["完成", "归档"].includes(p.status))
                      .slice(0, 4)
                      .map((p) => (
                        <button key={p.key} onClick={() => void open(p)}>
                          {p.title} <State row={p} />
                        </button>
                      ))
                  ) : (
                    <p className="text-xs text-muted">
                      {word(
                        "未来状态不作预测。",
                        "Future state is not predicted.",
                      )}
                    </p>
                  )}
                  {selected < today ? (
                    <p className="text-xs text-muted">
                      {word(
                        "状态截至当日最后一条记录；打开详情查看当前状态和历史。",
                        "State at the last recorded change on that day. Details show current state and history.",
                      )}
                    </p>
                  ) : null}
                  <button
                    onClick={() => {
                      setView("work");
                      setType("project");
                    }}
                  >
                    {word("查看所有项目", "All projects")} ({projects.length})
                  </button>
                </section>
              ) : null}
              <div id="work-agenda">
                {agenda.map(renderGroup)}
                {!busy && !agenda.length ? (
                  <p className="wc-empty">
                    {word(
                      "此日期没有匹配的工作。未排期工作可在按工作视图中查看。",
                      "No matching work on this date. Unscheduled work is available in By work.",
                    )}
                  </p>
                ) : null}
              </div>
            </>
          ) : (
            <div id="work-grid" className="wc-work-list">
              {roots?.items.map((r) => (
                <TreeRow
                  key={r.key}
                  row={r}
                  snapshot={data!.snapshot}
                  open={open}
                />
              ))}
              {roots?.total === 0 ? <p className="wc-empty">{word("没有此类事项", "No items")}</p> : null}
              {roots && roots.total > 0 ? (
                <div className="wc-actions">
                  <button
                    disabled={offset === 0 || busy}
                    onClick={() => void changePage(Math.max(0, offset - 50))}
                  >
                    {word("上一页", "Previous")}
                  </button>
                  <span>
                    {Math.min(offset + 1, roots.total)}–
                    {Math.min(offset + 50, roots.total)} / {roots.total}
                  </span>
                  <button
                    disabled={roots.next_offset === null || busy}
                    onClick={() => void changePage(roots.next_offset!)}
                  >
                    {word("下一页", "Next")}
                  </button>
                </div>
              ) : null}
            </div>
          )}
          {detail && data ? (
            <Modal
              id="work-calendar-detail"
              title={detail.title}
              onClose={closeDetail}
            >
              <div className="wc-heading">
                <h3>{detail.title}</h3>
                <button
                  aria-label={word("关闭详情", "Close detail")}
                  onClick={closeDetail}
                >
                  ×
                </button>
              </div>
              <State row={detail} />
              <p className="text-xs text-muted">
                {detail.owner} · {word("记录时点", "As of")}{" "}
                {dateTime(data.as_of)}
              </p>
              {detail.type === "routine" && detail.routine ? (
                <>
                  <RoutineCard
                    r={detail.routine}
                    store={actionStore}
                    timezone="Asia/Shanghai"
                  />
                  <RoutineMetadata
                    key={detail.key}
                    routine={detail.routine}
                    projects={projects}
                    done={reload}
                  />
                  <button
                    onClick={() => {
                      setRoutineEditor(detail.routine!);
                      closeDetail();
                    }}
                  >
                    {word("修改执行计划", "Edit execution plan")}
                  </button>
                  <PagedRows
                    snapshot={data.snapshot}
                    mode="children"
                    itemKey={detail.key}
                    open={open}
                  />
                </>
              ) : null}
              {detail.type === "project" ? (
                <>
                  <p>{detail.description}</p>
                  <p>
                    {word("目标日", "Target date")}:{" "}
                    {detail.date || word("未排期", "Unscheduled")}
                  </p>
                  <ProjectStatusControl
                    projectId={detail.id!}
                    status={displayProjectStatus({ status: detail.status })}
                    store={actionStore}
                  />
                  <ProjectDate
                    key={detail.key}
                    row={detail}
                    store={store}
                    done={reload}
                  />
                  <p className="text-xs text-muted">
                    {word(
                      "当前项目状态；历史见下方记录",
                      "Current project state; history below",
                    )}
                  </p>
                  <details>
                    <summary>{word("状态历史", "Status history")}</summary>
                    {detail.status_history?.length ? (
                      detail.status_history.map((h) => (
                        <p key={h.time}>
                          {dateTime(h.time)} · {h.from} → {h.to} {h.reason}
                        </p>
                      ))
                    ) : (
                      <p>
                        {word(
                          "当日状态未记录",
                          "Historical state not recorded",
                        )}
                      </p>
                    )}
                  </details>
                  <PagedRows
                    snapshot={data.snapshot}
                    mode="children"
                    itemKey={detail.key}
                    open={open}
                  />
                </>
              ) : null}
              {detail.work ? (
                <WorkContent
                  row={detail}
                  store={actionStore}
                  snapshot={data.snapshot}
                  open={open}
                  onFile={setPreview}
                  done={reload}
                />
              ) : null}
              {detail.type === "project" && detail.id ? <ExecutionDetails kind="projects" id={detail.id} refreshKey={data.snapshot} /> : detail.work?.id ? <ExecutionDetails kind="works" id={detail.work.id} refreshKey={data.snapshot} /> : null}
              {detail.type === "event" && detail.event ? (
                <>
                  <p>
                    {detail.event.start} — {detail.event.end}
                  </p>
                  <p>{detail.event.description}</p>
                  <button
                    onClick={() => {
                      setEventEditor({
                        date: detail.date!,
                        event: detail.event,
                      });
                      closeDetail();
                    }}
                  >
                    {word("编辑日程", "Edit event")}
                  </button>
                </>
              ) : null}
              {detail.type === "history" ? (
                <>
                  <p>
                    {detail.date} · {detail.count} {word("条记录", "records")}
                  </p>
                  <PagedRows
                    key={data.snapshot + detail.key}
                    snapshot={data.snapshot}
                    mode="children"
                    itemKey={detail.key}
                    open={open}
                  />
                </>
              ) : null}
              {detail.type === "run" ? (
                <p>
                  {detail.status === "coalesced"
                    ? word(
                        "本次未另开工作。调度处置原因：",
                        "No new work was started. Scheduler disposition: ",
                      )
                    : word(
                        "没有可关联的工作记录，状态待核验。",
                        "No associated work record; status requires verification. ",
                      )}
                  {detail.reason || ""}
                </p>
              ) : null}
              <div className="wc-actions">
                {detail.date ? (
                  <button onClick={() => locate(detail)}>
                    {word("在日历中定位", "Locate in calendar")}
                  </button>
                ) : null}
                {detail.can_continue ? (
                  <button onClick={() => gotoConversation(detail, true)}>
                    {t("workpane.continueWork")}
                  </button>
                ) : null}
                {detail.owner_bot_id ? (
                  <button onClick={() => gotoConversation(detail)}>
                    {word("打开工作对话", "Open conversation")}
                  </button>
                ) : null}
                {detail.parent ? (
                  <button
                    onClick={() =>
                      void open({
                        key: detail.parent!,
                        type: "",
                        title: "",
                        status: "",
                      })
                    }
                  >
                    {word("查看所属工作", "Parent work")}
                  </button>
                ) : null}
              </div>
            </Modal>
          ) : null}
          {eventEditor ? (
            <CalendarEventEditor
              store={store}
              projectOptions={projects.map((p) => ({
                id: p.id!,
                title: p.title,
              }))}
              date={eventEditor.date}
              event={eventEditor.event}
              onClose={() => {
                setEventEditor(null);
                reload();
              }}
            />
          ) : null}
          {routineEditor ? (
            <RoutineEditor
              routine={routineEditor === "new" ? undefined : routineEditor}
              date={selected}
              store={store}
              onClose={() => setRoutineEditor(null)}
              done={() => {
                setRoutineEditor(null);
                reload();
              }}
            />
          ) : null}
          {preview ? (
            <FileInspector
              key={preview.id}
              artifact={preview}
              store={{ ...store, setPreviewArtifact: setPreview }}
              forceModal
            />
          ) : null}
        </section>
      </CalendarBusy.Provider>
    </CalendarReload.Provider>
  );
}

function WorkContent({
  row,
  store,
  snapshot,
  open,
  onFile,
  done,
}: {
  row: CalendarRow;
  store: Store;
  snapshot: string;
  open: (r: CalendarRow) => void;
  onFile: (a: Artifact) => void;
  done: () => void;
}) {
  const word = useWords(),
    { t } = useTranslation(),
    work = row.work!;
  return (
    <>
      <p className="wc-description">{work.goal}</p>
      <p className="text-xs text-muted">
        {word(
          row.date_basis === "scheduled" ? "计划时间" : "创建时间",
          row.date_basis === "scheduled" ? "Scheduled" : "Created",
        )}
        : {dateTime(row.scheduled_for ?? work.scheduled_for ?? work.created)} ·
        Asia/Shanghai
      </p>
      {row.actual_started ? (
        <p className="text-xs text-muted">
          {word("实际开始", "Started")}: {dateTime(row.actual_started)}
        </p>
      ) : null}
      {row.last_execution_ended ? (
        <p className="text-xs text-muted">
          {word("最近执行结束", "Last execution ended")}:{" "}
          {dateTime(row.last_execution_ended)}
        </p>
      ) : null}
      {work.progress_phase ? (
        <p data-testid="work-progress-phase" className="wc-warning">
          {progressPhaseText(work.progress_phase, t)}
        </p>
      ) : null}
      {row.reason ? (
        <p className="wc-warning">{friendlyError(row.reason)}</p>
      ) : null}
      {row.stopping ? (
        <p className="wc-warning">
          {word("停止待确认", "Stop pending confirmation")}
        </p>
      ) : null}
      {row.can_stop ? (
        <Act
          label={word("停止本次工作", "Stop this work")}
          store={store}
          run={() => api("work/" + row.id + "/cancel", {})}
        />
      ) : null}
      <Facts
        value={checkpointView(work.checkpoint, t)}
        labels={Object.fromEntries(
          ["phase", "summary", "completed", "next_actions", "blocked_on"].map(
            (k) => [k, t("work.checkpoint." + k)],
          ),
        )}
      />
      {row.artifacts?.map((a) => (
        <FileChip key={a.id} artifact={a} onOpen={onFile} />
      ))}
      {row.exchanges?.length ? (
        <details>
          <summary>
            {t("workpane.botMessages")} ({row.exchanges.length})
          </summary>
          {row.exchanges.map((x) => (
            <div key={x.id} className="wc-description">
              <p>
                {x.source_name} → {x.target_name} ·{" "}
                {x.status && exchangeLabel[x.status]
                  ? t(exchangeLabel[x.status])
                  : x.status}
              </p>
              <p>{x.summary || x.request}</p>
            </div>
          ))}
        </details>
      ) : null}
      <TaskDetails key={row.key} ids={row.task_ids || []} store={store} />
      {row.child_count ? (
        <PagedRows
          key={row.key}
          snapshot={snapshot}
          mode="children"
          itemKey={row.key}
          open={open}
        />
      ) : null}
      {row.unread ? <ReadResults row={row} done={done} /> : null}
    </>
  );
}

function ProjectDate({
  row,
  store,
  done,
}: {
  row: CalendarRow;
  store: Store;
  done: () => void;
}) {
  const word = useWords();
  const [value, setValue] = useState(row.date || "");
  return (
    <div className="wc-actions">
      <input
        type="date"
        aria-label={word("项目目标日", "Project target date")}
        value={value}
        onChange={(e) => setValue(e.target.value)}
      />
      <button
        disabled={store.savingProjectDates.has(row.id!)}
        onClick={async () => {
          if (await store.saveProjectTargetDate(row.id!, value || null)) done();
        }}
      >
        {word("保存目标日", "Save target")}
      </button>
    </div>
  );
}
function ReadResults({ row, done }: { row: CalendarRow; done: () => void }) {
  const word = useWords(),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  return (
    <>
      <button
        disabled={busy}
        onClick={async () => {
          setBusy(true);
          try {
            for (const id of row.notification_ids || [])
              await api("notifications/" + id + "/read", {});
            done();
          } catch (e) {
            setError(friendlyError(e));
          } finally {
            setBusy(false);
          }
        }}
      >
        {word("标记结果已读", "Mark results read")}
      </button>
      {error ? <p role="alert">{error}</p> : null}
    </>
  );
}
function TaskDetails({ ids, store }: { ids: string[]; store: Store }) {
  const word = useWords();
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        {word("执行与协作记录", "Execution records")} ({ids.length})
      </summary>
      {open && <TaskPages key={JSON.stringify(ids)} ids={ids} store={store} />}
    </details>
  );
}

function TaskPages({ ids, store }: { ids: string[]; store: Store }) {
  const word = useWords();
  const [tasks, setTasks] = useState<Task[]>([]);
  const [request, setRequest] = useState({start: 0});
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    const page = ids.slice(request.start, request.start + 10);
    if (!page.length) return;
    setError("");
    Promise.all(page.map((id) => api<Task>("tasks/" + encodeURIComponent(id))))
      .then((rows) => {
        if (live) setTasks((old) => [...old, ...rows]);
      })
      .catch((e) => {
        if (live) setError(friendlyError(e));
      });
    return () => { live = false; };
    // The parent keys this component by the ordered IDs.
  }, [request]);
  const loading = !error && tasks.length < Math.min(ids.length, request.start + 10);
  return (
    <>
      {error ? <p role="alert">{error}</p> : null}
      {tasks.map((t) => (
        <TaskPanel key={t.id} t={t} store={store} />
      ))}
      {ids.length > tasks.length && (
        <button disabled={loading} onClick={() => setRequest({start: tasks.length})}>
          {loading ? word("正在读取…", "Loading…") : error ? word("重试", "Retry") : word("更多执行记录", "More executions")}
        </button>
      )}
    </>
  );
}
function RoutineMetadata({
  routine,
  projects,
  done,
}: {
  routine: Routine;
  projects: CalendarRow[];
  done: () => void;
}) {
  const word = useWords(),
    [title, setTitle] = useState(
      routine.title || routine.instruction?.split("\n")[0].slice(0, 100) || "",
    ),
    [project, setProject] = useState(routine.display_project_id || ""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  return (
    <form
      className="wc-form"
      onSubmit={async (e) => {
        e.preventDefault();
        if (busy) return;
        setBusy(true);
        try {
          await api("routines/" + routine.id + "/metadata", {
            revision: routine.revision,
            title,
            display_project_id: project || null,
          });
          done();
        } catch (e) {
          setError(friendlyError(e));
        } finally {
          setBusy(false);
        }
      }}
    >
      <label>
        {word("计划短标题", "Short title")}
        <input
          required
          maxLength={100}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
      </label>
      <label>
        {word("所属项目（仅整理显示）", "Project (display only)")}
        <select value={project} onChange={(e) => setProject(e.target.value)}>
          <option value="">{word("独立计划", "Independent routine")}</option>
          {projects.map((p) => (
            <option key={p.key} value={p.id}>
              {p.title}
            </option>
          ))}
        </select>
      </label>
      <button disabled={busy}>
        {word("保存名称与归属", "Save display details")}
      </button>
      {error ? <p role="alert">{error}</p> : null}
    </form>
  );
}
function RoutineEditor({
  routine,
  date,
  store,
  onClose,
  done,
}: {
  routine?: Routine;
  date: string;
  store: Store;
  onClose: () => void;
  done: () => void;
}) {
  const word = useWords();
  const [instruction, setInstruction] = useState(routine?.instruction || ""),
    [kind, setKind] = useState(routine?.schedule?.type || "one-shot");
  const [clock, setClock] = useState(routine?.schedule?.time || "09:00"),
    [at, setAt] = useState(routine?.schedule?.at || date + "T09:00"),
    [minutes, setMinutes] = useState(routine?.schedule?.minutes || 65),
    [zone, setZone] = useState(routine?.timezone || "Asia/Shanghai");
  const [weekdays, setWeekdays] = useState<number[]>(
    routine?.schedule?.weekdays || [0, 1, 2, 3, 4],
  );
  const keys = useRef(new Map<string, string>()),
    [uncertain, setUncertain] = useState(false);
  const [owner, setOwner] = useState(routine?.owner_bot_id || "bot-main"),
    [grant, setGrant] = useState(false),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    const schedule =
      kind === "interval"
        ? { type: kind, minutes }
        : kind === "one-shot"
          ? { type: kind, at }
          : {
              type: kind,
              time: clock,
              ...(kind === "weekly" ? { weekdays } : {}),
            };
    const path = routine ? "routines/" + routine.id + "/edit" : "routines",
      body = {
        instruction,
        schedule,
        timezone: zone,
        ...(routine
          ? { revision: routine.revision }
          : { owner_bot_id: owner, authority: { grant_write: grant } }),
      };
    const signature = path + JSON.stringify(body);
    if (!keys.current.has(signature))
      keys.current.set(signature, crypto.randomUUID());
    try {
      await api(path, body, keys.current.get(signature));
      setUncertain(false);
      await store.refresh();
      done();
    } catch (e) {
      setUncertain(!(e instanceof ApiError));
      setError(friendlyError(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      id="routine-editor"
      title={word("执行计划", "Schedule work")}
      onClose={() => {
        if (!busy) onClose();
      }}
    >
      <form className="wc-form" onSubmit={submit}>
        <h3>{word("执行计划", "Schedule work")}</h3>
        <fieldset disabled={busy || uncertain} className="wc-fields">
          <label htmlFor="routine-instruction">
            {word("工作目标", "Goal")}
          </label>
          <textarea
            id="routine-instruction"
            required
            maxLength={8000}
            value={instruction}
            onChange={(e) => setInstruction(e.target.value)}
          />
          {!routine ? (
            <label>
              {word("负责 Bot", "Responsible Bot")}
              <select value={owner} onChange={(e) => setOwner(e.target.value)}>
                {store.snapshot?.bots.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          <label>
            {word("计划类型", "Schedule type")}
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              {[
                ["one-shot", "预约一次", "Once"],
                ["daily", "每天", "Daily"],
                ["weekly", "每周", "Weekly"],
                ["interval", "间隔", "Interval"],
              ].map(([v, z, e]) => (
                <option value={v} key={v}>
                  {word(z, e)}
                </option>
              ))}
            </select>
          </label>
          {kind === "one-shot" ? (
            <label>
              {word("执行日期与时间", "Date and time")}
              <input
                required
                type="datetime-local"
                value={at}
                onChange={(e) => setAt(e.target.value)}
              />
            </label>
          ) : kind === "interval" ? (
            <label>
              {word("间隔分钟", "Interval minutes")}
              <input
                required
                type="number"
                min={1}
                max={10080}
                value={minutes}
                onChange={(e) => setMinutes(Number(e.target.value))}
              />
            </label>
          ) : (
            <label>
              {word("时间", "Time")}
              <input
                required
                type="time"
                value={clock}
                onChange={(e) => setClock(e.target.value)}
              />
            </label>
          )}
          {kind === "weekly" ? (
            <fieldset>
              <legend>{word("每周哪几天", "Days of week")}</legend>
              {word("一 二 三 四 五 六 日", "Mon Tue Wed Thu Fri Sat Sun")
                .split(" ")
                .map((d, i) => (
                  <label key={i}>
                    <input
                      type="checkbox"
                      checked={weekdays.includes(i)}
                      onChange={(e) =>
                        setWeekdays(
                          e.target.checked
                            ? [...weekdays, i].sort()
                            : weekdays.filter((v) => v !== i),
                        )
                      }
                    />
                    {d}
                  </label>
                ))}
            </fieldset>
          ) : null}
          <label>
            {word("计划时区", "Schedule timezone")}
            <input
              required
              value={zone}
              onChange={(e) => setZone(e.target.value)}
            />
          </label>
          {routine ? (
            <p>
              {word(
                "修改执行定义后暂停未来调度，需要批准新版本。正在执行的工作保持原授权。",
                "Changing the execution definition pauses future scheduling until the new version is approved. Existing runs retain their original authority.",
              )}
            </p>
          ) : (
            <label>
              <input
                type="checkbox"
                checked={grant}
                onChange={(e) => setGrant(e.target.checked)}
              />
              {word(
                "授予此计划长期写入权限",
                "Grant standing write authority to this schedule",
              )}
            </label>
          )}
        </fieldset>
        {uncertain ? (
          <p>
            {word(
              "请求结果尚未确认，请保持原内容重试。",
              "The request is unconfirmed. Retry the same content.",
            )}
          </p>
        ) : null}
        {error ? <p role="alert">{error}</p> : null}
        <div className="wc-actions">
          <button type="submit" disabled={busy}>
            {word(
              uncertain
                ? "重试保存"
                : routine
                  ? "保存并待批准"
                  : "创建并启用计划",
              uncertain
                ? "Retry save"
                : routine
                  ? "Save for approval"
                  : "Create and enable schedule",
            )}
          </button>
          <button type="button" disabled={busy} onClick={onClose}>
            {word("取消", "Cancel")}
          </button>
        </div>
      </form>
    </Modal>
  );
}
