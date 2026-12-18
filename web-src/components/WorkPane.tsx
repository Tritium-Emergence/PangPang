import {useEffect, useRef, useState, useLayoutEffect} from 'react';
import {useTranslation} from 'react-i18next';
import type {Store} from '../store';
import type {Task, Artifact, Work} from '../types';
import {api} from '../api';
import type {AttentionTarget} from './AttentionBar';
import {PER_PAGE, pageWindow, workListRows, workWindowIncomplete} from '../pure';
import {friendlyError} from '../display';
import {FileChip} from './FileChip';
import {WorkCalendar} from './WorkCalendar';
import {TaskPanel, BotProposalCard, EvidenceAction} from './WorkActions';
export {RecoveryActions} from './WorkActions';

function usePager<T>(items: T[], rootRef: React.RefObject<HTMLElement>) {
  const [page, setPage] = useState(0);
  const {pg, pages, start, end} = pageWindow(items.length, page);
  const anchor = useRef<number | null>(null);
  useLayoutEffect(() => {
    if (anchor.current == null || !rootRef.current) return;
    const after = rootRef.current.getBoundingClientRect().top;
    const sp = scrollParent(rootRef.current);
    sp.scrollTop += after - anchor.current;
    anchor.current = null;
  });
  const go = (next: number) => {
    if (rootRef.current) anchor.current = rootRef.current.getBoundingClientRect().top;
    setPage(next);
  };
  return {pg, pages, total: items.length, slice: items.slice(start, end), go};
}

function scrollParent(node: HTMLElement): HTMLElement {
  for (let n = node.parentElement; n; n = n.parentElement) {
    const o = getComputedStyle(n).overflowY;
    if ((o === 'auto' || o === 'scroll') && n.scrollHeight > n.clientHeight) return n;
  }
  return (document.scrollingElement as HTMLElement) || document.documentElement;
}

function Pager({pg, pages, total, go}: {pg: number; pages: number; total: number; go: (n: number) => void}) {
  const {t: tr} = useTranslation();
  if (pages <= 1) return null;
  return (
    <div className="pager col-span-full mt-2 flex items-center justify-center gap-3 text-sm">
      <button className="rounded border border-line px-2 py-1 disabled:opacity-40" disabled={pg === 0} onClick={() => go(pg - 1)}>‹ {tr('workpane.prevPage')}</button>
      <span className="pager-info text-muted">{tr('workpane.pagerInfo', {page: pg + 1, pages, total})}</span>
      <button className="rounded border border-line px-2 py-1 disabled:opacity-40" disabled={pg >= pages - 1} onClick={() => go(pg + 1)}>{tr('workpane.nextPage')} ›</button>
    </div>
);
}

function useArtifactPager(
  rootRef: React.RefObject<HTMLElement>,
  refreshKey: string,
  enabled: boolean,
  onError: (message: string) => void,
) {
  const [items, setItems] = useState<Artifact[]>([]);
  const [page, setPage] = useState(0);
  const [cursors, setCursors] = useState<Array<string | null>>([null]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const anchor = useRef<number | null>(null);
  const requestSeq = useRef(0);
  const loaded = useRef<string>();

  const load = async (index: number, cursor: string | null) => {
    const seq = ++requestSeq.current;
    setLoading(true);
    try {
      const q = cursor ? '&cursor=' + encodeURIComponent(cursor): '';
      const result = await api<{items: Artifact[]; next_cursor?: string | null}>(`artifacts?limit=10${q}`);
      if (seq !== requestSeq.current) return; // stale refresh/page response
      if (index === 0) loaded.current = refreshKey;
      setItems(result.items || []);
      setNextCursor(result.next_cursor || null);
      setPage(index);
    } catch (error: any) {
      if (seq !== requestSeq.current) return;
      // Report through friendlyError like every other call site; this was the only
      // place that surfaced a raw server code. A failed page read deliberately mutates
      // NOTHING else: items/nextCursor/page keep their last good values, so the reader
      // stays exactly where they were. Resetting to page 1 here would yank someone
      // browsing deep history back to the top on a single transient failure.
      onError(friendlyError(error));
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  };

  useEffect(() => {
    if (!enabled) { setLoading(false); return; }
    if (loaded.current !== refreshKey) {
      setCursors([null]);
      void load(0, null);
    }
    return () => { requestSeq.current++; };
    // A new newest Artifact invalidates the first-page cursor chain. Other snapshot
    // refreshes do not reset a user who is browsing older history.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, refreshKey]);

  useLayoutEffect(() => {
    if (anchor.current == null || !rootRef.current) return;
    const after = rootRef.current.getBoundingClientRect().top;
    const sp = scrollParent(rootRef.current);
    sp.scrollTop += after - anchor.current;
    anchor.current = null;
  });

  const go = async (next: number) => {
    if (next < 0) return;
    let cursor = cursors[next];
    if (next === page + 1) {
      if (!nextCursor) return;
      cursor = nextCursor;
      setCursors((prev) => {
        const copy = prev.slice(0, next);
        copy[next] = nextCursor;
        return copy;
      });
    }
    if (cursor === undefined) return;
    if (rootRef.current) anchor.current = rootRef.current.getBoundingClientRect().top;
    await load(next, cursor);
  };

  return {items, page, nextCursor, loading, go};
}

function ArtifactPager({page, nextCursor, loading, go}: {
  page: number;
  nextCursor: string | null;
  loading: boolean;
  go: (n: number) => Promise<void>;
}) {
  const {t: tr} = useTranslation();
  if (page === 0 && !nextCursor) return null;
  return (
    <div className="pager artifact-pager col-span-full mt-2 flex items-center justify-center gap-3 text-sm">
      <button className="rounded border border-line px-2 py-1 disabled:opacity-40" disabled={page === 0 || loading} onClick={() => void go(page - 1)}>‹ {tr('workpane.prevPage')}</button>
      <span className="pager-info text-muted">{tr('workpane.artifactPageInfo', {page: page + 1})}{loading ? ` · ${tr('workpane.loading')}`: ''}</span>
      <button className="rounded border border-line px-2 py-1 disabled:opacity-40" disabled={!nextCursor || loading} onClick={() => void go(page + 1)}>{tr('workpane.nextPage')} ›</button>
    </div>
);
}


const LIST_PAGE = 10;
const OUTSIDE_SKIP = new Set(['failed', 'cancelled', 'linked', 'archived']);

function WorkList({store}: {store: Store}) {
  const {t: tr} = useTranslation();
  const snap = store.snapshot!;
  const base = workListRows(snap.work || []);
  const [extra, setExtra] = useState<Work[]>([]);
  const [visible, setVisible] = useState(LIST_PAGE);
  const [after, setAfter] = useState<string | null>(null);
  const [end, setEnd] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const incomplete = workWindowIncomplete(snap);
  const merged = (() => {
    const seen = new Set(base.map((row) => row.id));
    const out = [...base];
    for (const row of extra) if (row.id && !seen.has(row.id)) { seen.add(row.id); out.push(row); }
    return out;
  })();
  const shown = merged.slice(0, visible);
  const moreInMemory = merged.length > visible;
  const edge = snap.work?.[0]?.id || '';

  const more = async () => {
    if (moreInMemory) { setVisible((n) => n + LIST_PAGE); return; }
    if (!incomplete || end || loading) return;
    setLoading(true);
    setError('');
    const cursor = after || edge;
    try {
      const page = await api<{items?: Work[]; next_after?: string | null}>(
        'work?newest=1&limit=' + LIST_PAGE + (cursor ? '&after=' + encodeURIComponent(cursor) : ''));
      const items = (page.items || []).filter((row) => row?.id && row.kind !== 'dreaming' && !row.room && !OUTSIDE_SKIP.has(row.status || ''));
      setExtra((prev) => {
        const seen = new Set([...base, ...prev].map((row) => row.id));
        return [...prev, ...items.filter((row) => !seen.has(row.id))];
      });
      setVisible((n) => n + LIST_PAGE);
      if (!page.next_after) setEnd(true);
      else setAfter(page.next_after);
    } catch (e: unknown) {
      setError(friendlyError(e));
    } finally {
      setLoading(false);
    }
  };

  const openWork = (row: Work) => {
    const room = row.room ? (snap.projects || []).find((p) => p.room_work_id === row.id) : undefined;
    if (room) { store.selectProject(room.id); store.gotoChat(); return; }
    if (row.owner_bot_id) store.select(row.owner_bot_id);
    store.setContinueTarget({id: row.id, goal: row.goal || ''});
    store.gotoChat();
  };

  return <div id="work-list" data-testid="work-list">
    {shown.map((row) => <div key={row.id} className="wc-row" data-work-list={row.id}>
      <div className="wc-row-name">
        <button type="button" onClick={() => openWork(row)}>{row.goal || row.id}</button>
        <p className="text-xs text-muted">{row.attention ? tr('attention.' + row.attention) : (row.status || '')}</p>
      </div>
    </div>)}
    {!shown.length ? <p className="wc-empty" data-testid={incomplete && !end ? 'work-list-incomplete' : 'work-list-empty'}>
      {tr(incomplete && !end ? 'workpane.listIncompleteEmpty' : 'workpane.listEmpty')}
    </p> : null}
    {shown.length && incomplete ? <p className="wc-warning" data-testid="work-list-incomplete">{tr('workpane.listIncomplete')}</p> : null}
    {error ? <p role="alert">{error}</p> : null}
    {moreInMemory || (incomplete && !end) ? <button type="button" data-testid="work-list-more" disabled={loading} onClick={() => void more()}>
      {tr(loading ? 'workpane.loading' : moreInMemory ? 'workpane.listMore' : 'workpane.listContinue')}
    </button> : null}
  </div>;
}

export function WorkPane({store, target, onLocated}: {store: Store; target?: AttentionTarget; onLocated: () => void}) {
  const {t: tr} = useTranslation();
  const snap = store.snapshot!;
  const taskRef = useRef<HTMLDivElement>(null), artifactRef = useRef<HTMLDivElement>(null);
  const tasks = [...(snap.tasks || [])].filter(t => !(t.dreaming && ['succeeded','cancelled'].includes(t.status))).reverse();
  const tp = usePager<Task>(tasks, taskRef);
  const [jump, setJump] = useState<string>();
  const [tab, setTab] = useState<'list' | 'calendar' | 'history'>(target?.kind === 'routine' ? 'calendar' : 'list');
  useEffect(() => {
    if (target?.kind === 'routine') setTab('calendar');
    else if (target?.kind === 'proposal') setTab('history');
  }, [target]);
  useLayoutEffect(() => {
    const proposal = target?.kind === 'proposal';
    if (!proposal && !jump) return;
    const card = proposal
      ? [...document.querySelectorAll<HTMLElement>('#bot-proposals [data-bot-proposal-card]')].find(el => el.dataset.botProposalCard === target.id)
      : [...taskRef.current!.querySelectorAll<HTMLElement>('[data-task]')].find(el => el.dataset.task === jump);
    if (card) {
      card.focus({preventScroll: true});
      card.scrollIntoView({block: 'center'});
    } else store.setNotice(tr('attention2.changed'));
    if (proposal) onLocated();
    setJump(undefined);
  }, [target, jump]);
  const latestArtifactId = snap.artifacts[snap.artifacts.length - 1]?.id || '';
  const [showArtifacts, setShowArtifacts] = useState(false);
  const history = tab !== 'calendar';
  const ap = useArtifactPager(artifactRef, latestArtifactId, history && showArtifacts, message => store.setNotice(message));
  return <section id="work-view" className="scroll-none flex-1 overflow-auto p-5">
    <div className="wc-tabs" role="tablist">
      <button type="button" data-work-tab="list" aria-pressed={tab === 'list'} onClick={() => setTab('list')}>{tr('workpane.tabList')}</button>
      <button type="button" data-work-tab="calendar" aria-pressed={tab === 'calendar'} onClick={() => setTab('calendar')}>{tr('workpane.tabCalendar')}</button>
      <button type="button" data-work-tab="history" aria-pressed={tab === 'history'} onClick={() => setTab('history')}>{tr('workpane.tabHistory')}</button>
    </div>
    {tab === 'list' ? <WorkList store={store} /> : null}
    {tab === 'calendar' ? <WorkCalendar store={store} routineTarget={target?.kind === 'routine' ? target.id : undefined} onLocated={onLocated} /> : null}
    <div id="bot-proposals">{snap.bot_proposals?.filter(p => p.approval_state === 'pending').map(p => <BotProposalCard key={p.id} p={p} store={store} />)}</div>
    {history ? <>
      <details id="work-history" className="work-secondary" open={tab === 'history' || tasks.some(t => t.status === 'unknown' || t.status === 'awaiting_approval') || !!snap.claims?.length}><summary>{tr('workpane.executionTasks')}</summary>
        {(snap.claims || []).map(c => <div key={c.id} className="panel task rounded-xl border border-warn/40 p-4">
          <p>{tr('workpane.claimPending')} · {c.key}</p><p>{tr('workpane.claimNote')}</p>
          <EvidenceAction store={store} claim={c} />
        </div>)}
        <div id="recovery" className="flex flex-wrap gap-2">
          {tasks.map((task, index) => task.status === 'unknown' || task.status === 'awaiting_approval'
            ? <button key={task.id} data-locate-task={task.id} className="rounded border border-line px-2 py-2 text-left text-sm"
                title={task.id} onClick={() => { tp.go(Math.floor(index / PER_PAGE)); setJump(task.id); }}>
                {tr(task.status === 'unknown' ? 'workpane.statusUnknown' : 'task.awaiting_approval')} · {(task.prompt || task.id).slice(0, 60)}
              </button> : null)}
        </div>
        <div id="tasks" ref={taskRef} className="grid gap-3">{tp.slice.map(t => <TaskPanel key={t.id} t={t} store={store} />)}<Pager {...tp} /></div>
      </details>
      <details className="work-secondary" onToggle={e => setShowArtifacts(e.currentTarget.open)}><summary>{tr('workpane.artifacts')}</summary>
        <div id="artifacts" ref={artifactRef}>{ap.items.map(a => <div key={a.id} data-artifact={a.id} className="panel artifact-card py-2"><FileChip artifact={a} onOpen={store.setPreviewArtifact} /></div>)}<ArtifactPager page={ap.page} nextCursor={ap.nextCursor} loading={ap.loading} go={ap.go} /></div>
      </details>
    </> : null}
  </section>;
}
