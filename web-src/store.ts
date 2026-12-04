import {useCallback, useEffect, useRef, useState} from 'react';
import {api, ApiError} from './api';
import {applyPreviewFrame, mergeRefreshScope, mergeRefreshWant, reconcilePendingSends, refreshWant, type PendingSend, type RefreshScope, type RefreshWant} from './pure';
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

export interface Preview {text: string; rev: number; done: boolean; bot_id?: string}
export interface ContinueTarget {id: string; goal: string}
export interface Attachment {id: string; name: string; preview?: string; uploading?: boolean}
export interface ProjectDateSuggestion {projectId: string; date: string}

export interface Store {
  previewArtifact: Artifact | null;
  setPreviewArtifact: (artifact: Artifact | null) => void;
  snapshot: Snapshot | null;
  messages: Message[];
  previews: Map<string, Preview>; // turn_id -> ephemeral streaming preview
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

export function useStore(): Store {
  const [previewArtifact, setPreviewArtifact] = useState<Artifact | null>(null);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [previews, setPreviews] = useState<Map<string, Preview>>(new Map());
  const [pendingSends, setPendingSends] = useState<PendingSend[]>([]);
  const [authed, setAuthed] = useState(true);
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

  // Fetch the selected bot's messages, tagged with the bot id so a late response for a
  // previous bot can never overwrite the current one (bot-switch race). Also prunes
  // previews whose durable final message has landed (retain-until-persisted handoff).
  const loadMessages = useCallback(async (bot: string, snap?: Snapshot) => {
    const projectId = selectedProjectIdRef.current;
    const msgs = projectId
      ? await api<Message[]>(`projects/${projectId}/messages`)
      : await api<Message[]>(`bots/${bot}/messages`);
    if (selectedRef.current !== bot) return; // selection moved on — drop stale result
    if ((selectedProjectIdRef.current || null) !== (projectId || null)) return;
    setMessages(msgs);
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
    setPreviews((prev) => {
      let changed = false;
      const n = new Map(prev);
      for (const [turnId] of prev) {
        if (persisted.has(turnId) || (liveTurns && !liveTurns.has(turnId))) { n.delete(turnId); changed = true; }
      }
      return changed ? n: prev;
    });
  }, []);

  const refresh = useCallback(async (scope: RefreshScope = 'all') => {
    if (running.current) {
      pendingWant.current = mergeRefreshWant(pendingWant.current, scope);
      return;
    }
    running.current = true;
    let want = refreshWant(scope);
    try {
      while (want.snapshot || want.messages) {
        pendingWant.current = {snapshot: false, messages: false};
        if (want.snapshot) {
          const snap = await api<Snapshot>('snapshot');
          setAuthed(true);
          snapRef.current = snap;
          setSnapshot(snap);
        }
        if (want.messages) await loadMessages(selectedRef.current, snapRef.current ?? undefined);
        want = pendingWant.current;
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setAuthed(false);
    } finally {
      running.current = false;
      const leftover = pendingWant.current;
      if (leftover.snapshot || leftover.messages) {
        pendingWant.current = {snapshot: false, messages: false};
        const next: RefreshScope = leftover.snapshot && leftover.messages ? 'all' : leftover.snapshot ? 'snapshot' : 'messages';
        void refresh(next);
      }
    }
  }, [loadMessages]);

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
    setMessages([]);
    setPreviews(new Map());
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
    setMessages([]);
    setPreviews(new Map());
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

  // After a bot switch, fetch the new bot's messages (select() already cleared the old
  // ephemeral state synchronously). Keyed on `selected`; skips the initial mount (the
  // login/refresh path loads bot-main).
  const firstSel = useRef(true);
  useEffect(() => {
    if (firstSel.current) { firstSel.current = false; if (!selectedProjectId) return; }
    if (authed) void loadMessages(selected);
  }, [selected, selectedProjectId, authed, loadMessages]);

  const login = useCallback(async (token: string) => {
    await api('login', {token});
    setAuthed(true);
    await refresh();
  }, [refresh]);

  const logout = useCallback(async () => {
    await api('logout', {});
    setAuthed(false);
    setProjectDateSuggestion(null);
  }, []);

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
    let refreshTimer: number | undefined;
    const es = new EventSource(projectId
      ? '/api/v1/projects/' + projectId + '/stream?deltas=1'
      : '/api/v1/bots/' + bot + '/stream?deltas=1');
    es.onmessage = (e) => {
      let m: any;
      try { m = JSON.parse(e.data); } catch { return; }
      if (!m.turn_id) return;
      if (m.done) {
        // Mark the preview done but KEEP it until the durable final message with the
        // same turn_id arrives (pruned in refresh()). This retain-until-persisted
        // handoff prevents a flash gap where neither preview nor final is shown.
        // Turn completion always re-reads the snapshot: the stream is not authority.
        setPreviews((prev) => {
          const next = applyPreviewFrame(prev.get(m.turn_id), {done: true});
          if (!next) return prev;
          const n = new Map(prev); n.set(m.turn_id, next); return n;
        });
        window.clearTimeout(refreshTimer);
        refreshTimer = window.setTimeout(() => void refresh('all'), 50);
        return;
      }
      setPreviews((prev) => {
        const cur = prev.get(m.turn_id);
        const next = applyPreviewFrame(cur, m);
        if (!next || next === cur) return prev;
        const n = new Map(prev); n.set(m.turn_id, next); return n;
      });
    };
    es.onerror = () => {};
    return () => { window.clearTimeout(refreshTimer); es.close(); };
  }, [authed, selected, selectedProjectId, refresh]);

  // initial load
  useEffect(() => { void refresh(); }, [refresh]);

  return {previewArtifact, setPreviewArtifact, snapshot, messages, previews, pendingSends, pushPendingSend, dropPendingSend, authed, selected, selectedProjectId, projectDateSuggestion, clearProjectDateSuggestion, savingProjectDates, saveProjectTargetDate, liveSelected, liveProject, selectionToken, selectionCurrent, select, selectProject, refresh, login, logout, connection, notice, setNotice, continueTarget, setContinueTarget, attached, setAttached};
}
