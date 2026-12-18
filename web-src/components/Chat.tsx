import {friendlyError} from '../display';
import {useCallback, useEffect, useLayoutEffect, useMemo, useRef, useSyncExternalStore} from 'react';
import {useTranslation} from 'react-i18next';
import type {Store} from '../store';
import type {Task} from '../types';
import {MessageBubble} from './MessageBubble';
import {api} from '../api';
import {RecoveryActions} from './WorkActions';
import {TurnFailure} from './TurnFailure';
import {RunPreview} from './RunPreview';
import {ApprovalButtons} from './ApprovalButtons';
import {clock, dateTime} from '../display';
import {CHAT_PROGRESS_REFRESH_MS, botAwaitingApproval, chatActivityLine, chatProgressRefreshDue, chatStatusSentence, pendingApprovalHint, pickChatProgressTask, privateActiveTurns, privateProgressWork, roomPreviewSpeaker, splitPinnedTimeline, visibleChatMessages} from '../pure';
import {conversationActivity, currentWorkId} from '../scope';

// Chat log. RCB-critical:
// - messages are keyed by stable m.id so React reconciles in place and never rebuilds
// the subtree (scroll stability + node identity).
// - a streaming preview (data-testid=stream-preview) shows only for a turn whose
// durable assistant message has NOT yet landed; once it lands the final bubble
// (data-testid=assistant-msg) renders and the preview is pruned by the store
// (retain-until-persisted hand-off, no flash gap).
// - approval / cancel cards read server status; the client renders request progress
// but never committed reality early (handled in MessageBubble + TaskCard).
export function Chat({store, botId}: {store: Store; botId: string}) {
  const {t} = useTranslation();
  const snap = store.snapshot!;
  const scrollRef = useRef<HTMLDivElement>(null);
  const atBottomRef = useRef(true);

  // setup_result stays stored for the model. The timeline omits that payload.
  const {transcript, loadOlder} = store;
  const visible = useMemo(() => visibleChatMessages(transcript.rows), [transcript.rows]);
  const anchor = useRef<{node: HTMLElement; top: number} | null>(null);
  // Measure the first visible element immediately before the prepend commit.
  // Adjust by its actual movement so native scroll anchoring is not counted twice.
  useLayoutEffect(() => {
    const saved = anchor.current;
    if (!saved || transcript.loading) return;
    anchor.current = null;
    if (saved.node.isConnected && scrollRef.current) {
      scrollRef.current.scrollTop += saved.node.getBoundingClientRect().top - saved.top;
    }
  }, [transcript]);
  function captureAnchor() {
    const el = scrollRef.current;
    if (el) {
      const top = el.getBoundingClientRect().top;
      const node = [...el.querySelectorAll<HTMLElement>('[data-timeline]')].find(n => n.getBoundingClientRect().bottom > top);
      if (node) anchor.current = {node, top: node.getBoundingClientRect().top};
      atBottomRef.current = false;
    }
  }

  // Approval cards for this bot's work. Only tasks still waiting for the user:
  // an approved task's record lives with the task (Inspector / Work), not as a
  // growing pile of history in the conversation. The card is pinned after every
  // message so a later line cannot bury the one-tap approve control.
  const project = store.selectedProjectId
    ? (snap.projects || []).find((item) => item.id === store.selectedProjectId)
    : undefined;
  const myWorkIds = new Set((snap.work || []).filter((w) => project
    ? w.id === project.room_work_id
    : (w.owner_bot_id === botId && !w.room)).map((w) => w.id));
  // Bot-wide, not the conversation's activity.tasks and not the live preview.
  const taskCards = botAwaitingApproval(snap.tasks || [], myWorkIds);
  const approvalHint = pendingApprovalHint(taskCards.length, t);

  // Unknown recovery cards (named action, not anonymous spinner).
  const unknownTasks = (snap.tasks || []).filter((t) => t.status === 'unknown' && (project
    ? !!project.room_work_id && t.work_id === project.room_work_id
    : (t.owner_bot_id === botId && !(snap.work || []).find((w) => w.id === t.work_id && w.room))));

  // Streaming previews whose final message is not yet persisted.
  const persistedTurnIds = useMemo(() => new Set(store.messages.filter((m) => m.kind === 'assistant' && m.turn_id).map((m) => m.turn_id)), [store.messages]);
  const previews = useSyncExternalStore(store.previews.subscribe, store.previews.getSnapshot);
  const livePreviews = [...previews.entries()].filter(([turnId, p]) => p.text && !persistedTurnIds.has(turnId));

  // A height change matters for following the tail. Token frames that stay
  // on the same line need no synchronous layout read.
  const timelineRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (el && atBottomRef.current) el.scrollTop = el.scrollHeight;
  }, [store.messages, store.pendingSends, taskCards.length, unknownTasks.length]);

  // Room messages must never replace the adjacency marker for a private chat.
  // The first pending send can create this tab's stream after the initial read.
  const lastId = useMemo(() => {
    const latest = visibleChatMessages(store.messages);
    return latest[latest.length - 1]?.id;
  }, [store.messages]);
  useEffect(() => {
    if (!lastId || store.selectedProjectId) return;
    try {
      const sid = sessionStorage.getItem('conversationStreamId:' + botId);
      if (!sid) return;
      const key = 'lastSeenEventId:' + botId + ':' + sid;
      if (sessionStorage.getItem(key) !== lastId) sessionStorage.setItem(key, lastId);
    } catch { /* Optional adjacency hint. Sending checks storage separately. */ }
  }, [lastId, botId, store.selectedProjectId, store.pendingSends]);

  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const onScroll = () => { atBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60; };
    el.addEventListener('scroll', onScroll);
    return () => el.removeEventListener('scroll', onScroll);
  }, []);

  // The keyboard resizes this scroller without a React render. Stay on the latest
  // line when the reader was already pinned there.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => {
      if (atBottomRef.current) el.scrollTop = el.scrollHeight;
    });
    observer.observe(el);
    if (timelineRef.current) observer.observe(timelineRef.current);
    return () => observer.disconnect();
  }, []);

  const botName = useCallback((id?: string) => snap.bots.find((b) => b.id === id)?.name || id || t('chat.botFallback'), [snap.bots, t]);
  const pendingSends = store.pendingSends.filter((p) => p.botId === (project ? 'room:' + project.id : botId));
  // Retain the bubble elements and their reply handlers across preview paints.
  const {setContinueTarget, setPreviewArtifact} = store;
  const history = useMemo(() => visible.map((m) => ({
    key: 'message-' + m.id, at: m.created || 0,
    node: <MessageBubble m={m} snap={snap} onOpenFile={setPreviewArtifact} botName={botName} roomLeadId={project?.owner_bot_id} onReply={(workId) => {
      if (project) return;
      const goal = snap.work.find((w) => w.id === workId)?.goal || '';
      setContinueTarget({id: workId, goal});
    }} />,
  })), [visible, snap, setPreviewArtifact, botName, project, setContinueTarget]);
  const {flow, pinned} = splitPinnedTimeline([
    ...history,
    ...taskCards.map((task) => ({key: 'approval-' + task.id, at: task.created || 0, pin: true as const, node: <TaskCard task={task} store={store} />})),
    ...pendingSends.map((p) => ({key: 'pending-' + p.id, at: p.created || 0, node: <div data-testid="pending-msg"><MessageBubble m={{id: p.id, kind: 'user', from: 'user', content: p.text, created: p.created}} snap={snap} botName={botName} /></div>})),
  ]);
  const curId = project ? project.room_work_id : currentWorkId(botId, store.messages);
  const current = snap.work.find((w) => w.id === curId);
  const currentTurn = [...snap.turns].reverse().find(turn => turn.work_id === curId && (project || turn.bot_id === botId));
  const failedTurn = currentTurn?.status === 'blocked' && !currentTurn.recovery_dispatched &&
    current && ['active', 'blocked'].includes(current.status || '') ? currentTurn : null;
  // A tab may still be reading a delivered conversation while this Bot works on
  // another job. This display fallback does not alter Inspector/action scope.
  const progressWork = current?.attention === 'working' ? current : project ? undefined : privateProgressWork(snap.work, botId, current);
  const activity = conversationActivity(snap, botId, progressWork?.id || curId);
  const active = project
    ? snap.turns.filter((t) => t.work_id === project.room_work_id && ['queued', 'running', 'starting'].includes(t.status || ''))
    : privateActiveTurns(snap.turns, snap.work, botId);
  const exchange = activity.exchange; // scope.ts owns the in-scope predicate
  const delegated = snap.work.find((w) => activity.scope.has(w.id) && w.owner_bot_id !== botId && w.attention === 'working');
  const recovering = snap.turns.some((t) => activity.scope.has(t.work_id || '') && t.recovery_dispatched && activity.tasks.some((task) => task.id === t.recovery_dispatched));
  // Describe durable activity facts. Work badges and attention remain server-owned.
  const delegate = exchange ? {bot: exchange.target_bot_id, text: exchange.request || exchange.summary}: delegated ? {bot: delegated.owner_bot_id, text: delegated.goal}: null;
  // A streaming preview still suppresses this whole bubble. The dispatched sentence
  // names the same task as the denseline, not whichever row the snapshot listed first.
  const progressTask = pickChatProgressTask(activity.tasks)?.task;
  const progress = chatStatusSentence({
    streaming: livePreviews.length > 0,
    thinking: active.length > 0,
    recovering,
    delegate: delegate ? {name: snap.bots.find((b) => b.id === delegate.bot)?.name || delegate.bot || '', text: delegate.text || ''}: null,
    task: progressTask,
    awaitingResult: !!progressWork,
  }, t);
  const progressLine = progress ? chatActivityLine(activity.tasks, t) : null;
  const hasProgressWork = !!progressWork;
  const activeTaskCount = activity.tasks.length;
  const refreshSnapshot = store.refresh;
  // The empty hint centers with h-full, which needs a parent of definite height.
  // Stretch this live region only while the chat is empty. The progress line is a
  // sibling below it; a permanent h-full overflows the scroller by that line.
  const needsExecutor = snap.setup.capabilities.some(c => c.capability === 'executor' && c.state === 'unconfigured');
  const showEmpty = !store.messagesLoading && !store.readFailed && visible.length === 0 && taskCards.length === 0 && unknownTasks.length === 0 && !pendingSends.length && !progress && !livePreviews.length && !failedTurn;

  // Re-read the snapshot while this chat has active work and the tab is visible.
  // The run log can grow without a status change, and that growth does not emit
  // an event, so the poll is what lets the denseline move.
  useEffect(() => {
    if (!hasProgressWork && activeTaskCount === 0) return;
    let timer = 0;
    const stop = () => { window.clearInterval(timer); timer = 0; };
    const arm = () => {
      stop();
      if (!chatProgressRefreshDue({visible: document.visibilityState === 'visible', hasProgressWork, activeTaskCount})) return;
      timer = window.setInterval(() => { void refreshSnapshot('snapshot'); }, CHAT_PROGRESS_REFRESH_MS);
    };
    arm();
    document.addEventListener('visibilitychange', arm);
    return () => { stop(); document.removeEventListener('visibilitychange', arm); };
  }, [hasProgressWork, activeTaskCount, refreshSnapshot]);

  return (
    <div
      id="messages"
      data-testid="chat-log"
      ref={scrollRef}
      className="scroll-none flex-1 px-5 py-4"
    >
      <div ref={timelineRef} aria-live="polite" className={showEmpty ? 'h-full' : undefined}>
        {store.messagesLoading && !store.readFailed ? <p role="status" className="text-sm text-muted">{t('file.loading')}</p> : null}
        {(transcript.more || !!transcript.gaps?.length) && <div className="text-center">
          {transcript.error && <p role="status" className="text-warn">{t('history.' + transcript.error)}</p>}
          <button data-testid="older-messages" className="min-h-11 text-sm text-brand" disabled={transcript.loading}
            onClick={() => { atBottomRef.current = false; void loadOlder(captureAnchor); }}>
            {t(transcript.loading ? 'file.loading' : transcript.error === 'expired' ? 'recovery.retry' : transcript.gaps?.length ? 'history.gap' : 'history.older')}
          </button>
        </div>}
        {showEmpty ? (
          <div data-testid="chat-empty" className="grid h-full place-items-center text-center text-muted">
            <div>
              <h2 className="text-lg font-medium text-ink">{t(needsExecutor ? 'chat.emptyTitle' : 'chat.startTitle')}</h2>
              <p className="mt-1 text-sm">{t(needsExecutor ? 'chat.emptyHint' : 'chat.startHint')}</p>
            </div>
          </div>
): null}

        {flow.map((item) => <div key={item.key} data-timeline={item.key} data-created={item.at}>{item.node}</div>)}
        {failedTurn && <TurnFailure key={failedTurn.id} turn={failedTurn} store={store}
          actorName={project ? snap.bots.find(bot => bot.id === failedTurn.bot_id)?.name || failedTurn.bot_id : undefined} />}

        {unknownTasks.map((task: Task) => (
          <RecoveryCard key={task.id} task={task} snap={snap} store={store} />
))}

        {progress ? <div className="bubble thinking my-2 max-w-[80%] text-sm" role="status">
          {/* One Bot timeline can hold several live Works, so a Work-scoped bubble names its Work. */}
          <div className="source text-xs text-muted">{botName(botId)}{!active.length && progressWork ? ` · ${progressWork.goal}`: ''}</div>
          <div className="body mt-1 rounded-2xl bg-raised px-4 py-2 text-muted shadow-sm">{progress}</div>
        </div>: null}
        {livePreviews.map(([turnId, p]) => {
          // The speaker is the turn's acting Bot, never the previously selected one.
          const speaker = project
            ? roomPreviewSpeaker(p.bot_id, snap.turns.find((t) => t.id === turnId)?.bot_id)
            : botId;
          return (
          <div key={'preview-' + turnId} data-testid="stream-preview" data-turn={turnId} className="my-2 max-w-[80%]">
            <div className="text-xs text-muted">{speaker ? botName(speaker) : ''}{project && speaker && speaker === project.owner_bot_id ? ' · ' + t('msg.leadTag') : ''}</div>
            <div className="body mt-1 whitespace-pre-wrap rounded-2xl bg-raised px-4 py-2 text-ink shadow-sm">{p.text}</div>
          </div>
          );
        })}
      </div>
      {/* Outside the live region: the clock changes on each poll and must not be announced. */}
      {progress && progressLine ? <div data-testid="chat-progress-line" aria-hidden="true" className="-mt-1 mb-2 max-w-[80%] px-4 text-xs text-muted">{progressLine}</div>: null}
      {pinned.length ? (
        <div data-testid="approval-pin" className="sticky bottom-0 z-10 bg-surface">
          {approvalHint ? <div data-testid="approval-hint" role="status" className="px-1 py-2 text-sm text-warn">{approvalHint}</div>: null}
          {pinned.map((item) => <div key={item.key} data-timeline={item.key} data-created={item.at} data-pinned="approval">{item.node}</div>)}
        </div>
      ): null}
    </div>
);
}

// Inline approval card for an awaiting task. RCB: it stays "需你确认" until the server
// durably approves; the approve button only renders request progress (disabled while in
// flight). The card leaves the chat only when server truth says the task is no longer
// awaiting — never optimistically.
function TaskCard({task, store}: {task: Task; store: Store}) {
  const {t} = useTranslation();
  return (
    <div className="bubble tcard awaiting my-2 max-w-[80%] rounded-2xl border border-warn/40 bg-warn/5 px-4 py-3">
      {task.created ? <time className="text-xs text-muted" title={dateTime(task.created)}>{clock(task.created)}</time>: null}
      <div className="text-xs font-medium text-muted">{t('chat.awaitingApprovalLabel')}</div>
      <p className="mt-1 text-sm">{t('chat.needsConfirm')}</p>
      <p className="mt-1 text-xs text-muted">{(task.prompt || '').slice(0, 160)}</p>
      <p className="mt-1 text-xs text-muted">{t('chat.executorPrefix', {id: task.installation_id || '—'})}</p>
      <RunPreview task={task} />
      <div className="mt-2 flex gap-2">
        <ApprovalButtons task={task} store={store} single={t('chat.approve')} />
        <ActionButton label={t('chat.cancel')} ghost run={() => api(`tasks/${task.id}/cancel`, {})} store={store} />
      </div>
    </div>
);
}

// Named recovery card for an unknown task. Explicit "停止此工作"
// action; never an anonymous spinner.
function RecoveryCard({task, snap, store}: {task: Task; snap: Store['snapshot']; store: Store}) {
  const {t} = useTranslation();
  const work = (snap!.work || []).find((w) => w.id === task.work_id);
  return (
    <div className="bubble warning my-2 max-w-[80%] rounded-2xl border border-warn/40 bg-warn/5 px-4 py-3" data-task={task.id}>
      <div className="text-xs font-medium text-warn">{t('chat.needsAttention')} · {work?.goal || task.work_id}</div>
      <p className="mt-1 break-words text-sm">{t('chat.unknownTaskNote', {id: task.id})}</p>
      <RecoveryActions task={task} store={store} />
      <div className="mt-2 flex gap-2">
        <ActionButton label={t('chat.stopWork')} run={() => api(`work/${task.work_id}/cancel`, {})} store={store} />
      </div>
    </div>
);
}

// A button that renders ONLY request progress: disabled while the POST is in flight,
// then a store refresh reflects the durable server truth. It never writes committed
// state locally (RCB).
function ActionButton({label, run, store, ghost}: {label: string; run: () => Promise<unknown>; store: Store; ghost?: boolean}) {
  const busy = useRef(false);
  return (
    <button
      className={`rounded-lg px-3 py-1.5 text-sm ${ghost ? 'border border-line text-muted': 'bg-brand text-white'}`}
      onClick={async (e) => {
        const btn = e.currentTarget;
        if (busy.current) return;
        busy.current = true; btn.disabled = true;
        try { await run(); store.setNotice(null); await store.refresh(); }
        catch (err: any) { store.setNotice(friendlyError(err)); btn.disabled = false; }
        finally { busy.current = false; }
      }}
    >
      {label}
    </button>
);
}
