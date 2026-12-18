import {useCallback, useEffect, useRef, useState} from 'react';
import {api, ApiError, InvalidResponse} from './api';
import {applyPreviewFrame, type PreviewFrame, type PreviewState, mergeRefreshScope, mergeRefreshWant, reconcilePendingSends, refreshWant, type PendingSend, type RefreshScope, type RefreshWant} from './pure';
import type {Snapshot, Message, Artifact} from './types';

// THE single data coordinator: "one root data entry, no second domain
// store"). It owns server truth plus ephemeral UI:
// snapshot — the whole dashboard projection (/api/v1/snapshot), read verbatim
// messages — the selected bot's conversation (/api/v1/bots/{id}/messages)
// previews — ephemeral per-turn streaming text from the /bots/{id}/stream SSE
// pendingSends — local user bubbles for sends not yet present in messages
// SSE only INVALIDATES (triggers a refetch) or APPENDS an ephemeral preview; it never
// patches/invents domain truth. Single-flight coalescing mirrors the old app.js so a
// burst of /events during an active turn collapses into one in-flight refresh + one
// replay (not N concurrent snapshot fetches).

// One buffer per coordinator. Fold every revision, publish at most one immutable
// snapshot per paint. Only the chat subscribes, never the application root.
function createPreviews() {
  const listeners = new Set<() => void>();
  const pending = new Map<string, PreviewState>();
  let snapshot = new Map(pending);
  let paint: number | undefined;
  function publish() {
    paint = undefined;
    snapshot = new Map(pending);
    listeners.forEach(notify => notify());
  }
  function schedule() {
    if (paint === undefined) paint = requestAnimationFrame(publish);
  }
  return {
    subscribe(notify: () => void) {
      listeners.add(notify);
      return () => { listeners.delete(notify); };
    },
    getSnapshot: (): ReadonlyMap<string, PreviewState> => snapshot,
    frame(id: string, frame: PreviewFrame) {
      const before = pending.get(id);
      const next = applyPreviewFrame(before, frame);
      if (!next || next === before) return;
      pending.set(id, next);
      schedule();
    },
    prune(persisted: Set<string | undefined>, live: Set<string> | null) {
      for (const id of pending.keys()) {
        if (persisted.has(id) || (live && !live.has(id))) {
          pending.delete(id);
          schedule();
        }
      }
    },
    clear() {
      if (paint !== undefined) cancelAnimationFrame(paint);
      paint = undefined;
      pending.clear();
      if (snapshot.size) publish();
    },
  };
}

export interface ContinueTarget {id: string; goal: string}
export interface Attachment {id: string; name: string; preview?: string; uploading?: boolean; oversizedImageBytes?: number}
export interface ProjectDateSuggestion {projectId: string; date: string}

// Validate the wire collections before publishing either React state or refs.
// Keep the actual server objects, including fields added by newer servers.
const record = (x: unknown) => x !== null && typeof x === 'object' && !Array.isArray(x);
const rows = (x: unknown) => Array.isArray(x) && x.every(record);
function validSnapshot(s: Snapshot) {
  return typeof s.setup?.model?.configured === 'boolean' && rows(s.setup.requests)
    && rows(s.setup.capabilities) && record(s.attention_summary)
    && [s.bots, s.work, s.turns, s.tasks, s.artifacts, s.exchanges, s.notifications,
      s.claims, s.projects, s.routines, s.hosts, s.installations, s.models, s.devices,
      s.probes, s.routine_runs].every(rows)
    && s.bots.length > 0 && s.bots.every(b => typeof b.id === 'string' && b.id && typeof b.name === 'string')
    && (s.calendar_events === undefined || rows(s.calendar_events))
    && (s.bot_proposals === undefined || rows(s.bot_proposals));
}

function validMessages(list: Message[]) {
  return Array.isArray(list) && list.every(m => typeof m?.id === 'string' && m.id
    && typeof m.kind === 'string' && (m.created == null ||
      (Number.isFinite(m.created) && Math.abs(m.created) <= 8.64e12))
    && (m.artifact_refs == null || Array.isArray(m.artifact_refs)));
}

const MESSAGE_PAGE = 200;
const messagePath = (bot: string, project: string | null) =>
  project ? `projects/${project}/messages` : `bots/${bot}/messages`;

// History is display-only. Current work, send reconciliation and approvals
// continue to use the latest authoritative page exclusively.
interface Transcript {
  rows: Message[];
  more: boolean;
  gaps?: string[]; // First message after each gap larger than one live page.
  loading?: boolean;
  error?: 'expired' | 'failed';
}
const emptyTranscript: Transcript = {rows: [], more: false};

function joinPages(older: Message[], newer: Message[]) {
  const ids = new Set(newer.map(m => m.id));
  return older.filter(m => !ids.has(m.id)).concat(newer);
}

export interface Store {
  gotoChat: () => void;
  messagesLoading: boolean;
  readFailed: boolean;
  previewArtifact: Artifact | null;
  setPreviewArtifact: (artifact: Artifact | null) => void;
  snapshot: Snapshot | null;
  messages: Message[];
  transcript: Transcript;
  loadOlder: (beforeInsert: () => void) => Promise<void>;
  previews: ReturnType<typeof createPreviews>; // turn_id -> ephemeral streaming preview
  pendingSends: PendingSend[];
  pushPendingSend: (pending: PendingSend) => void;
  dropPendingSend: (id: string) => void;
  authed: boolean;
  selected: string;
  // A monotonic selection generation. select() bumps it on EVERY switch, so an A→B→A
  // sequence yields three distinct generations (bot id alone cannot — ABA would alias).
  // Any async op captures (bot, generation) at start via selectionToken(); a late
  // completion may only touch current-Bot ephemeral UI state if captureGeneration still
  // equals the live generation (selectionCurrent()).
  liveSelected: () => string;
  selectionToken: () => number;
  selectionCurrent: (token: number) => boolean;
  select: (botId: string) => void;
  selectedProjectId: string | null;
  liveProject: () => string | null;
  selectProject: (projectId: string, suggestedDate?: string) => void;
  projectDateSuggestion: ProjectDateSuggestion | null;
  clearProjectDateSuggestion: (suggestion: ProjectDateSuggestion) => void;
  savingProjectDates: ReadonlySet<string>;
  saveProjectTargetDate: (projectId: string, targetDate: string | null) => Promise<boolean>;
  refresh: (scope?: RefreshScope) => Promise<void>;
  login: (token: string) => Promise<void>;
  logout: () => Promise<void>;
  connection: 'connecting' | 'connected' | 'reconnecting';
  notice: string | null;
  setNotice: (msg: string | null) => void;
  // Ephemeral per-bot UI state (allowed): the one-shot continuation target and pending
  // attachments. Both belong to the bot they were chosen for and are cleared on bot
  // switch (a prior bug). Shared by Composer / WorkPane / Inspector via the store so
  // they never depend on component mount order.
  continueTarget: ContinueTarget | null;
  setContinueTarget: (t: ContinueTarget | null) => void;
  attached: Attachment[];
  setAttached: (fn: (prev: Attachment[]) => Attachment[]) => void;
}

export function useStore(gotoChat: () => void): Store {
  const [previewArtifact, setPreviewArtifact] = useState<Artifact | null>(null);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [snapshotFailed, setSnapshotFailed] = useState(false);
  const [messagesFailed, setMessagesFailed] = useState(false);
  const [messagesLoading, setMessagesLoading] = useState(true);
  const [messages, setMessages] = useState<Message[]>([]);
  const [transcript, setTranscript] = useState(emptyTranscript);
  const expanded = useRef(false);
  const paging = useRef(false);
  const resetMessages = useCallback(() => {
    expanded.current = paging.current = false;
    setTranscript(emptyTranscript);
    setMessages([]);
  }, []);
  const [previews] = useState(createPreviews);
  const [pendingSends, setPendingSends] = useState<PendingSend[]>([]);
  const [authed, setAuthed] = useState<boolean | null>(null);
  const [selected, setSelected] = useState('bot-main');
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(null);
  const [projectDateSuggestion, setProjectDateSuggestion] = useState<ProjectDateSuggestion | null>(null);
  const [savingProjectDates, setSavingProjectDates] = useState<ReadonlySet<string>>(new Set());
  const pendingProjectDates = useRef(new Set<string>());
  const [connection, setConnection] = useState<Store['connection']>('connecting');
  const [notice, setNotice] = useState<string | null>(null);
  const [continueTarget, setContinueTarget] = useState<ContinueTarget | null>(null);
  const [attached, setAttached] = useState<Attachment[]>([]);

  // selected bot id as a ref so the SSE effects (mounted once) always read the latest
  // without resubscribing on every selection change.
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  const selectedProjectIdRef = useRef<string | null>(selectedProjectId);
  selectedProjectIdRef.current = selectedProjectId;
  // Monotonic selection generation (bumped on every switch) — the true epoch.
  const generation = useRef(0);

  // single-flight: while a refresh runs, coalesce callers into one follow-up.
  // snapshot-only does not reload the transcript.
  const running = useRef(false);
  const pendingWant = useRef<RefreshWant>({snapshot: false, messages: false});
  const snapRef = useRef<Snapshot | null>(null);

  const messageRead = useRef(0);
  const session = useRef(0);
  const endSession = useCallback(() => {
    session.current++;
    generation.current++;
    pendingWant.current = {snapshot: false, messages: false};
    snapRef.current = null;
    setAuthed(false);
    setSnapshot(null);
    resetMessages();
    setMessagesLoading(true);
    setPendingSends([]);
    previews.clear();
    setPreviewArtifact(null);
    setAttached([]);
    setContinueTarget(null);
    setProjectDateSuggestion(null);
    setNotice(null);
    setSnapshotFailed(false);
    setMessagesFailed(false);
  }, []);

  const loadOlder = async (beforeInsert: () => void) => {
    if (transcript.error === 'expired') {
      expanded.current = false;
      await refresh('messages');
      return;
    }
    const gap = transcript.gaps?.[0];
    const before = gap || transcript.rows[0]?.id;
    if (!before || (!gap && !transcript.more) || paging.current) return;
    const epoch = generation.current;
    const path = messagePath(selectedRef.current, selectedProjectIdRef.current);
    paging.current = expanded.current = true;
    setTranscript(prev => ({...prev, loading: true, error: undefined}));
    try {
      const page = await api<Message[]>(path + '?before=' + encodeURIComponent(before));
      if (epoch !== generation.current) return;
      if (!validMessages(page) || page.some(m => m.id === before)) throw new InvalidResponse();
      if (!expanded.current) return;
      beforeInsert();
      setTranscript(prev => {
        if (!gap) return {...prev, loading: false, rows: joinPages(page, prev.rows), more: page.length === MESSAGE_PAGE};
        const at = prev.rows.findIndex(m => m.id === gap);
        if (at < 0) return {...prev, loading: false};
        const older = prev.rows.slice(0, at);
        const combined = joinPages(older, page);
        const gaps = (prev.gaps || []).filter(id => id !== gap);
        if (page.length === MESSAGE_PAGE && combined.length === older.length + page.length) gaps.unshift(page[0].id);
        return {...prev, loading: false, gaps, rows: combined.concat(prev.rows.slice(at))};
      });
    } catch (error) {
      if (epoch !== generation.current) return;
      if (error instanceof ApiError && error.status === 401) { endSession(); return; }
      const expired = error instanceof ApiError && error.code === 'invalid_message_cursor';
      setTranscript(prev => ({...prev, loading: false, error: expired ? 'expired' : 'failed'}));
    } finally {
      if (epoch === generation.current) paging.current = false;
    }
  };

  // A selection read can overlap a refresh. Fence both success and failure by
  // selection epoch and read order, including A → B → A switches. Also prunes
  // previews whose durable final message has landed (retain-until-persisted handoff).
  const loadMessages = useCallback(async (bot: string, snap?: Snapshot) => {
    const projectId = selectedProjectIdRef.current;
    const epoch = generation.current;
    const read = ++messageRead.current;
    const current = () => epoch === generation.current && read === messageRead.current;
    let msgs: Message[];
    try {
      msgs = await api<Message[]>(messagePath(bot, projectId));
      if (!current()) return;
      if (!validMessages(msgs)) throw new InvalidResponse();
    } catch (e) {
      if (!current()) return;
      if (e instanceof ApiError && e.status === 401) endSession();
      else { setMessagesFailed(true); setMessagesLoading(false); }
      return;
    }
    setMessagesFailed(false);
    setMessagesLoading(false);
    setMessages(msgs);
    const retain = expanded.current && msgs.length === MESSAGE_PAGE;
    if (!retain) expanded.current = false;
    setTranscript(prev => {
      if (!retain) return {rows: msgs, more: msgs.length === MESSAGE_PAGE};
      const rows = joinPages(prev.rows, msgs);
      // A busy chat can advance by 200+ messages during a disconnect. Offer
      // bounded backfill instead of silently skipping rows or issuing a fetch loop.
      if (rows.length === prev.rows.length + msgs.length) {
        return {...prev, rows, gaps: [...(prev.gaps || []), msgs[0].id]};
      }
      return {...prev, rows};
    });
    const pendingScope = projectId ? 'room:' + projectId : bot;
    setPendingSends((prev) => {
      const mine = prev.filter((p) => p.botId === pendingScope);
      if (!mine.length) return prev;
      const kept = reconcilePendingSends(mine, msgs);
      if (kept.length === mine.length) return prev;
      return prev.filter((p) => p.botId !== pendingScope).concat(kept);
    });
    const persisted = new Set(msgs.filter((m) => m.kind === 'assistant' && m.turn_id).map((m) => m.turn_id));
    // A preview is only legitimately pending while its turn is still active. Prune it
    // when its durable final has landed OR when the turn is no longer active with no
    // final (failed/blocked/cancelled) — else partial ephemeral text would look
    // permanent (terminal-failure RCB hole). When no fresh snapshot is supplied
    // (bot-switch load), only the persisted-final rule applies.
    const liveTurns = snap
      ? new Set((snap.turns || []).filter((t) => ['queued', 'running', 'starting'].includes(t.status || '')).map((t) => t.id))
: null;
    previews.prune(persisted, liveTurns);
  }, [endSession]);

  const refresh = useCallback(async (scope: RefreshScope = 'all') => {
    if (running.current) {
      pendingWant.current = mergeRefreshWant(pendingWant.current, scope);
      return;
    }
    running.current = true;
    const activeSession = session.current;
    let want = refreshWant(scope);
    try {
      while (want.snapshot || want.messages) {
        pendingWant.current = {snapshot: false, messages: false};
        if (want.snapshot) {
          const snap = await api<Snapshot>('snapshot');
          if (session.current !== activeSession) return;
          if (!validSnapshot(snap)) throw new InvalidResponse();
          setSnapshotFailed(false);
          setAuthed(true);
          snapRef.current = snap;
          setSnapshot(snap);
        }
        if (want.messages) await loadMessages(selectedRef.current, snapRef.current ?? undefined);
        if (session.current !== activeSession) return;
        want = pendingWant.current;
      }
    } catch (e) {
      if (session.current !== activeSession) return;
      if (e instanceof ApiError && e.status === 401) endSession();
      else {
        setSnapshotFailed(true);
        // Keep initial SSE reset recovery and the last trusted view.
        setAuthed(current => current ?? true);
      }
    } finally {
      running.current = false;
      const leftover = pendingWant.current;
      if (leftover.snapshot || leftover.messages) {
        pendingWant.current = {snapshot: false, messages: false};
        const next: RefreshScope = leftover.snapshot && leftover.messages ? 'all' : leftover.snapshot ? 'snapshot' : 'messages';
        void refresh(next);
      }
    }
  }, [loadMessages, endSession]);

  const saveProjectTargetDate = useCallback(async (projectId: string, targetDate: string | null) => {
    // Keep the lock across room unmounts: an A → B → A switch cannot send an
    // overlapping write that races an earlier confirmation for A.
    if (pendingProjectDates.current.has(projectId)) return false;
    pendingProjectDates.current.add(projectId);
    setSavingProjectDates(new Set(pendingProjectDates.current));
    try {
      await api('projects/' + projectId + '/target-date', {target_date: targetDate});
      await refresh('snapshot');
      return true;
    } finally {
      pendingProjectDates.current.delete(projectId);
      setSavingProjectDates(new Set(pendingProjectDates.current));
    }
  }, [refresh]);

  const select = useCallback((botId: string) => {
    setProjectDateSuggestion(null);
    const leavingRoom = !!selectedProjectIdRef.current;
    if (selectedRef.current === botId && !leavingRoom) return;
    selectedProjectIdRef.current = null;
    selectedRef.current = botId; // live bot id (SSE effects read this)
    generation.current += 1; // bump the monotonic epoch (A→B→A yields 3 generations)
    // Clear per-bot ephemeral state in the SAME batch as the selection change so the new
    // bot is never painted with the previous bot's messages/previews/attachments/target
    // even for one frame (they belong to the bot they were chosen for, a prior bug).
    setSelectedProjectId(null);
    setSelected(botId);
    resetMessages();
    setMessagesLoading(true);
    setMessagesFailed(false);
    previews.clear();
    setContinueTarget(null);
    setAttached(() => []);
    setPreviewArtifact(null);
  }, []);
  const pushPendingSend = useCallback((pending: PendingSend) => {
    setPendingSends((prev) => prev.some((item) => item.id === pending.id) ? prev : [...prev, pending]);
  }, []);
  const dropPendingSend = useCallback((id: string) => {
    setPendingSends((prev) => prev.some((item) => item.id === id) ? prev.filter((item) => item.id !== id) : prev);
  }, []);
  const liveSelected = useCallback(() => selectedRef.current, []);
  const liveProject = useCallback(() => selectedProjectIdRef.current, []);
  const selectProject = useCallback((projectId: string, suggestedDate?: string) => {
    setProjectDateSuggestion(suggestedDate ? {projectId, date: suggestedDate} : null);
    if (selectedProjectIdRef.current === projectId) return;
    selectedProjectIdRef.current = projectId;
    generation.current += 1;
    setSelectedProjectId(projectId);
    resetMessages();
    setMessagesLoading(true);
    setMessagesFailed(false);
    previews.clear();
    setContinueTarget(null);
    setAttached(() => []);
    setPreviewArtifact(null);
  }, []);
  const selectionToken = useCallback(() => generation.current, []);
  const clearProjectDateSuggestion = useCallback((suggestion: ProjectDateSuggestion) => {
    // A late save must not dismiss a newer calendar choice, even in the same room.
    setProjectDateSuggestion((current) => current === suggestion ? null : current);
  }, []);
  const selectionCurrent = useCallback((token: number) => generation.current === token, []);

  // Initial load and login already read the transcript via refresh(). Only
  // a change of conversation needs its own read.
  useEffect(() => {
    if (generation.current) void loadMessages(selected);
  }, [selected, selectedProjectId, loadMessages]);

  const login = useCallback(async (token: string) => {
    await api('login', {token});
    setAuthed(true);
    await refresh();
  }, [refresh]);

  const logout = useCallback(async () => {
    await api('logout', {});
    endSession();
  }, [endSession]);

  // The first snapshot may fail before SSE can deliver its reset. Retry the
  // read once per initial failure. A second failure leaves the same state, so
  // no further timer is armed. Logout and a successful read cancel it.
  useEffect(() => {
    if (!authed || !snapshotFailed || snapshot) return;
    const timer = window.setTimeout(() => {
      if (!running.current && !snapRef.current) void refresh();
    }, 1000);
    return () => window.clearTimeout(timer);
  }, [authed, snapshotFailed, snapshot, refresh]);

  // Global events stream: a server tick only invalidates -> one debounced refresh.
  // Mounted once; stable; never reconnects on snapshot renders (SSE continuity).
  useEffect(() => {
    if (!authed) return;
    let timer: number | undefined;
    let pending: 'all' | 'messages' = 'messages';
    const es = new EventSource('/api/v1/events');
    es.onopen = () => setConnection('connected');
    es.onmessage = (ev) => {
      let type: string | undefined;
      try { type = JSON.parse(ev.data)?.type; } catch { type = undefined; }
      pending = mergeRefreshScope(pending, type);
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        const scope = pending;
        pending = 'messages';
        void refresh(scope);
      }, 200);
    };
    es.onerror = () => setConnection('reconnecting');
    return () => { window.clearTimeout(timer); es.close(); };
  }, [authed, refresh]);

  // Per-bot or per-room token delta stream: ephemeral preview only. Re-subscribes when
  // the selected bot or project room changes, but NOT on snapshot renders.
  useEffect(() => {
    if (!authed) return;
    const bot = selected;
    const projectId = selectedProjectId;
    const epoch = generation.current;
    let refreshTimer: number | undefined;
    const es = new EventSource(projectId
      ? '/api/v1/projects/' + projectId + '/stream?deltas=1'
      : '/api/v1/bots/' + bot + '/stream?deltas=1');
    es.onmessage = (e) => {
      if (generation.current !== epoch) return;
      let m: any;
      try { m = JSON.parse(e.data); } catch { return; }
      if (!m?.turn_id) return;
      previews.frame(m.turn_id, m);
      if (m.done) {
        // Mark the preview done but KEEP it until the durable final message with the
        // same turn_id arrives (pruned in refresh()). This retain-until-persisted
        // handoff prevents a flash gap where neither preview nor final is shown.
        // Turn completion always re-reads the snapshot: the stream is not authority.
        window.clearTimeout(refreshTimer);
        refreshTimer = window.setTimeout(() => void refresh('all'), 50);
      }
    };
    es.onerror = () => {};
    return () => { window.clearTimeout(refreshTimer); es.close(); };
  }, [authed, selected, selectedProjectId, refresh]);

  // initial load
  useEffect(() => { void refresh(); }, [refresh]);

  return {gotoChat, transcript, loadOlder, messagesLoading, readFailed: snapshotFailed || messagesFailed, previewArtifact, setPreviewArtifact, snapshot, messages, previews, pendingSends, pushPendingSend, dropPendingSend, authed: authed !== false, selected, selectedProjectId, projectDateSuggestion, clearProjectDateSuggestion, savingProjectDates, saveProjectTargetDate, liveSelected, liveProject, selectionToken, selectionCurrent, select, selectProject, refresh, login, logout, connection, notice, setNotice, continueTarget, setContinueTarget, attached, setAttached};
}
