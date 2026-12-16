import {Modal} from './Modal';
import {useMemo, useState} from 'react';
import {useTranslation} from 'react-i18next';
import type {Bot, Project, Work, Notification} from '../types';
import type {Store as StoreType} from '../store';
import {api} from '../api';
import {orderBots} from '../pure';
import {PROJECT_STATUS_LABEL_KEY, displayProjectStatus, sidebarProjects} from '../projectStatus';
import mark from '../mark.png';
import {ExecutionOptions, executionDefaults} from './ExecutionOptions';

function friendlyError(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

// Left rail. On >=sm it is a static column; on mobile it is an off-canvas drawer.
export function Sidebar({store, pane, setPane, navOpen, onClose}: {
  store: StoreType; pane: string; setPane: (p: 'chat' | 'work' | 'hosts') => void;
  navOpen: boolean; onClose: () => void;
}) {
  const {t} = useTranslation();
  const snap = store.snapshot!;
  const bots = orderBots(snap.bots.filter((b) => b.lifecycle !== 'archived'), snap.turns || []);
  const [editing, setEditing] = useState<Bot | null | undefined>(undefined);
  const [creating, setCreating] = useState(false);
  const unreadFor = (botId: string) => (snap.notifications || []).filter((n) => n.bot_id === botId && !n.read).length;
  const botName = (id?: string) => snap.bots.find((b) => b.id === id)?.name || id || '';

  const works = (snap.work || []).filter((w) => w.kind !== 'dreaming');
  const projectWork = useMemo(() => {
    const map = new Map<string, Work[]>();
    for (const w of works) if (w.project_id) (map.get(w.project_id) || map.set(w.project_id, []).get(w.project_id)!).push(w);
    return map;
  }, [works]);
  const workById = useMemo(() => new Map((snap.work || []).map((w) => [w.id, w])), [snap.work]);
  const dreamNotes = useMemo(() => {
    const notes = new Map<string, Notification[]>();
    for (const note of snap.notifications || []) {
      if (note.read || note.kind !== 'result' || !note.work_id) continue;
      const dream = workById.get(note.work_id);
      if (!dream || dream.kind !== 'dreaming' || !dream.project_id) continue;
      const list = notes.get(dream.project_id) || [];
      list.push(note);
      notes.set(dream.project_id, list);
    }
    return notes;
  }, [snap.notifications, workById]);

  const nav: {id: 'chat' | 'work' | 'hosts'; label: string}[] = [
    {id: 'chat', label: '◉ ' + t('nav.chat')}, {id: 'work', label: '▤ ' + t('nav.work')}, {id: 'hosts', label: '▦ ' + t('nav.hosts') + ' · ' + t('hosts.upgradeTitle')},
  ];

  const railProjects = sidebarProjects(snap.projects || []);

  const openRoom = (projectId: string) => {
    store.selectProject(projectId);
    setPane('chat');
    onClose();
  };

  return (
    <>
      {navOpen ? <div className="fixed inset-0 z-30 bg-black/30 sm:hidden" onClick={onClose} aria-hidden="true" />: null}
      <aside className={`z-40 flex w-64 shrink-0 flex-col border-r border-line bg-raised max-sm:fixed max-sm:inset-y-0 max-sm:left-0 max-sm:transition-transform ${navOpen ? 'max-sm:translate-x-0': 'max-sm:-translate-x-full'} sm:static sm:translate-x-0`}>
        <div className="px-5 py-4">
          <div className="flex items-center gap-2">
            <img src={mark} alt="" width={32} height={32} className="h-8 w-8 shrink-0" />
            <div className="leading-tight"><div className="font-semibold">{t('nav.brand')}</div><div className="text-[10px] tracking-widest text-muted">YOUR BOT HOME</div></div>
          </div>
        </div>
        <nav className="flex flex-col gap-1 px-3">
          {nav.map((n) => <button key={n.id} data-view={n.id} onClick={() => setPane(n.id)} className={`nav rounded-lg px-3 py-2 text-left text-sm ${pane === n.id ? 'active bg-surface font-medium text-ink': 'text-muted hover:bg-surface'}`}>{n.label}</button>)}
        </nav>
        <div className="flex min-h-0 flex-1 flex-col overflow-auto">
          <div className="flex items-center justify-between px-5 pb-1 pt-5">
            <p className="text-xs tracking-widest text-muted">{t('nav.partners')}</p>
            <span className="flex gap-2">
              <button id="add-bot" className="text-xs text-brand" title={t('nav.createBotTitle')} onClick={() => setEditing(null)}>＋</button>
              <button id="edit-bot" className="text-xs text-muted" title={t('nav.settingsTitle')} onClick={() => setEditing(snap.bots.find((b) => b.id === store.selected) || null)}>{t('nav.settings')}</button>
            </span>
          </div>
          <div id="bot-list" className="px-3">
            {bots.map((b) => {
              const unread = unreadFor(b.id);
              const busy = snap.work.some((w) => w.owner_bot_id === b.id && w.attention === 'working');
              const selected = b.id === store.selected && !store.selectedProjectId;
              return <button key={b.id} onClick={() => { store.select(b.id); setPane('chat'); onClose(); }} className={`bot-item flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm ${selected ? 'selected bg-surface font-medium': 'hover:bg-surface'}`}>
                <span className="bot-avatar text-brand" aria-hidden="true">{b.kind === 'main' ? '◉': '◇'}</span>
                {busy ? <span className="dot busy text-good" title={t('nav.busyTitle')} aria-label={t('nav.busy')}>●</span>: null}
                <span className="truncate">{b.name}</span>{unread > 0 ? <span className="unread-count ml-auto rounded-full bg-brand px-1.5 text-xs text-white">{unread}</span>: null}
              </button>;
            })}
          </div>
          <div className="flex items-center justify-between px-5 pb-1 pt-5">
            <p className="text-xs tracking-widest text-muted">{t('nav.projects')}</p>
            <button id="new-project" className="text-xs text-brand" title={t('workpane.newProject')} onClick={() => setCreating(true)}>＋</button>
          </div>
          <div id="projects-grid" className="grid gap-2 px-3 pb-3">
            {railProjects.length === 0 ? <div className="panel rounded-xl border border-line bg-surface p-3 text-xs text-muted">{t('workpane.noProjects')}</div>: null}
            {railProjects.map((p) => (
              <div
                key={p.id}
                role="button"
                tabIndex={0}
                onClick={() => openRoom(p.id)}
                onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openRoom(p.id); } }}
                className={`panel cursor-pointer rounded-xl border border-line p-3 text-left ${p.id === store.selectedProjectId ? 'bg-surface': 'bg-raised hover:bg-surface'}`}
              >
                <div className="flex items-start justify-between gap-2">
                  <h4 className="font-medium">{p.title}</h4>
                  <span className="shrink-0 rounded-full border border-line px-2 text-xs text-muted" data-project-status={displayProjectStatus(p)}>{t(PROJECT_STATUS_LABEL_KEY[displayProjectStatus(p)])}</span>
                </div>
                <p className="text-xs text-muted">{botName(p.owner_bot_id)} · {t('workpane.projectWorkCount', {n: projectWork.get(p.id)?.length || 0})}</p>
                {p.goal ? <p className="mt-1 text-sm">{p.goal}</p>: null}
                <p className="text-xs text-muted">{t('workpane.projectAttentionCount', {n: (projectWork.get(p.id) || []).filter((w) => ['needs_attention', 'blocked', 'working', 'unknown'].includes(w.attention || 'unknown')).length})}</p>
                {p.dream_alert?.kind === 'failed' ? <p className="mt-1 text-xs text-warn">{p.dream_alert.text || t('workpane.dreamFailed')}</p> : null}
                {p.dream_alert?.kind === 'needs_approval' ? <p className="mt-1 text-xs text-warn">{t('workpane.dreamNeedsApproval')}</p> : null}
                {(dreamNotes.get(p.id) || []).map((note) => (
                  <div key={note.id} data-dream-note={note.id} className="mt-2 rounded-lg border border-line bg-surface px-2 py-1.5" onClick={(e) => e.stopPropagation()}>
                    <p className="text-xs">{t('workpane.dreamPublished')}</p>
                    <button className="mt-1 text-xs text-brand" onClick={async () => {
                      try { await api(`notifications/${note.id}/read`, {}); await store.refresh(); }
                      catch (e: unknown) { store.setNotice(friendlyError(e)); }
                    }}>{t('workpane.dreamMarkRead')}</button>
                  </div>
                ))}
                {p.dreamed_at ? <button className="mt-1 block text-xs text-brand" data-dream-rollback={p.id} onClick={async (e) => {
                  e.stopPropagation();
                  try { await api(`projects/${p.id}/rollback-memory`, {}); store.setNotice(t('workpane.dreamRolledBack')); await store.refresh(); }
                  catch (e: unknown) { store.setNotice(friendlyError(e)); }
                }}>{t('workpane.dreamRollback')}</button> : null}
              </div>
            ))}
          </div>
        </div>
        <div className="flex items-center justify-between border-t border-line px-5 py-3 text-xs text-muted">
          <span>{store.connection === 'connected' ? t('nav.connected'): '◌'}</span>
          <button id="logout" onClick={() => void store.logout()} className="hover:text-ink">{t('nav.logout')}</button>
        </div>
      </aside>
      {editing !== undefined ? <BotDialog key={editing?.id || 'new'} bot={editing} store={store} onClose={() => setEditing(undefined)} />: null}
      {creating ? <ProjectDialog store={store} onClose={() => setCreating(false)} onCreated={(id) => { setCreating(false); openRoom(id); }} />: null}
    </>
);
}

function ProjectDialog({store, onClose, onCreated}: {store: StoreType; onClose: () => void; onCreated: (id: string) => void}) {
  const {t} = useTranslation();
  const snap = store.snapshot!;
  const partners = (snap.bots || []).filter((b) => b.lifecycle !== 'archived');
  const [title, setTitle] = useState('');
  const [goal, setGoal] = useState('');
  const [members, setMembers] = useState<string[]>(() => store.selected ? [store.selected] : []);
  const [lead, setLead] = useState(() => store.selected || partners[0]?.id || '');
  const [execution, setExecution] = useState(executionDefaults);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const toggle = (id: string) => {
    if (members.includes(id)) setExecution((current) => ({...current, collaborators: current.collaborators.filter((c) => c.bot_id !== id)}));
    setMembers((prev) => {
      const next = prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id];
      if (next.length === 1) setLead(next[0]);
      else if (!next.includes(lead) && next.length) setLead(next[0]);
      return next;
    });
  };

  return (
    <Modal id="project-dialog" title={t('workpane.newProject')} onClose={onClose}>
      <form onSubmit={async (e) => {
        e.preventDefault();
        if (!members.length) { setError(t('workpane.membersRequired')); return; }
        const leadId = members.length === 1 ? members[0] : lead;
        if (!leadId || !members.includes(leadId)) { setError(t('workpane.membersRequired')); return; }
        setSaving(true); setError('');
        try {
          const saved = await api<Project>('projects', {
            title: title.trim(), goal: goal.trim() || title.trim(),
            member_bot_ids: members, lead_bot_id: leadId,
            execution,
          });
          await store.refresh();
          onCreated(saved.id);
        } catch (err: any) { setError(err?.message || t('workpane.createProjectFailed')); }
        finally { setSaving(false); }
      }}>
        <h2 className="text-lg font-semibold">{t('workpane.newProject')}</h2>
        <label className="mt-3 block text-sm">{t('workpane.projectNamePrompt')}<input required value={title} onChange={(e) => setTitle(e.target.value)} className="mt-1 w-full rounded-lg border border-line px-2 py-1.5" /></label>
        <label className="mt-2 block text-sm">{t('workpane.projectGoal')}<input value={goal} onChange={(e) => setGoal(e.target.value)} className="mt-1 w-full rounded-lg border border-line px-2 py-1.5" /></label>
        <fieldset className="mt-3">
          <legend className="text-sm">{t('workpane.pickMembers')}</legend>
          <div className="mt-1 flex flex-col gap-1">
            {partners.map((b) => (
              <label key={b.id} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={members.includes(b.id)} onChange={() => toggle(b.id)} />
                <span>{b.name}</span>
              </label>
            ))}
          </div>
        </fieldset>
        <label className="mt-2 block text-sm">{t('workpane.lead')}
          <select value={members.length === 1 ? members[0] : lead} disabled={members.length <= 1} onChange={(e) => setLead(e.target.value)} className="mt-1 w-full rounded-lg border border-line px-2 py-1.5">
            {members.map((id) => <option key={id} value={id}>{partners.find((b) => b.id === id)?.name || id}</option>)}
          </select>
        </label>
        <ExecutionOptions value={execution} onChange={setExecution} bots={partners.filter((b) => members.includes(b.id))} installations={snap.installations || []} />
        {error ? <p role="alert" className="mt-2 text-xs text-warn">{error}</p>: null}
        <div className="mt-4 flex justify-end gap-2">
          <button type="button" className="rounded-lg border border-line px-3 py-1.5 text-sm" onClick={onClose}>{t('nav.cancel')}</button>
          <button className="rounded-lg bg-brand px-3 py-1.5 text-sm text-white disabled:opacity-50" disabled={saving}>{t('workpane.createProject')}</button>
        </div>
      </form>
    </Modal>
  );
}

function BotDialog({bot, store, onClose}: {bot: Bot | null; store: StoreType; onClose: () => void}) {
  const {t} = useTranslation();
  const snap = store.snapshot!;
  const [name, setName] = useState(bot?.name || '');
  const [role, setRole] = useState(bot?.role || '');
  const [instructions, setInstructions] = useState(bot?.instructions || '');
  const modelId = bot?.model_profile_id || snap.models[0]?.id || 'default';
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  return (
    <Modal id="bot-dialog" title={bot ? t('nav.editRole'): t('nav.createBot')} onClose={onClose} className="bot-modal">
      <form id="bot-form" onSubmit={async (e) => {
        e.preventDefault(); setSaving(true); setError('');
        const body: Record<string, unknown> = {name: name.trim(), role: role.trim(), instructions: instructions.trim() || role.trim(), model_profile_id: modelId};
        if (bot) body.revision = bot.revision;
        try {
          const saved = await api<Bot>(bot ? `bots/${bot.id}/update`: 'bots', body);
          store.select(saved.id); onClose(); await store.refresh();
        } catch (err: any) { setError(err?.message || t('nav.saveFailed')); }
        finally { setSaving(false); }
      }}>
        <h2 id="dialog-title" className="text-lg font-semibold">{bot ? t('nav.editRole'): t('nav.createBot')}</h2>
        <label className="mt-3 block text-sm">{t('nav.fieldName')}<input id="edit-name" required value={name} onChange={(e) => setName(e.target.value)} className="mt-1 w-full rounded-lg border border-line px-2 py-1.5" /></label>
        <label className="mt-2 block text-sm">{t('nav.fieldRole')}<input id="edit-role" required value={role} onChange={(e) => setRole(e.target.value)} className="mt-1 w-full rounded-lg border border-line px-2 py-1.5" /></label>
        <label className="mt-2 block text-sm">{t('nav.fieldInstructions')}<textarea id="edit-instructions" rows={5} value={instructions} onChange={(e) => setInstructions(e.target.value)} className="mt-1 w-full rounded-lg border border-line px-2 py-1.5" /></label>
        <label className="mt-2 block text-sm">{t('nav.fieldModel')}<select id="edit-model" disabled value={modelId} className="mt-1 w-full rounded-lg border border-line px-2 py-1.5">{snap.models.map((m) => <option key={m.id} value={m.id}>{t('nav.globalModel') + ' · ' + m.model}</option>)}</select></label>
        {error ? <p role="alert" className="mt-2 text-xs text-warn">{error}</p>: null}
        <div className="mt-4 flex items-center justify-between gap-2">
          <div>{bot && bot.kind !== 'main' ? <button id="archive" type="button" className="text-xs text-warn" onClick={async () => {
            if (!confirm(t('nav.archiveConfirm'))) return;
            setSaving(true);
            try {
              await api(`bots/${bot.id}/archive`, {});
              const fallback = snap.bots.find((b) => b.id !== bot.id && b.lifecycle !== 'archived' && b.kind === 'main') || snap.bots.find((b) => b.id !== bot.id && b.lifecycle !== 'archived');
              if (fallback) store.select(fallback.id);
              onClose(); await store.refresh();
            } catch (err: any) { setError(err?.message || t('nav.archiveFailed')); }
            finally { setSaving(false); }
          }}>{t('nav.archiveBot')}</button>: null}</div>
          <div className="flex gap-2">
            <button id="close-dialog" type="button" className="rounded-lg border border-line px-3 py-1.5 text-sm" onClick={onClose}>{t('nav.cancel')}</button>
            <button className="rounded-lg bg-brand px-3 py-1.5 text-sm text-white disabled:opacity-50" disabled={saving}>{t('nav.save')}</button>
          </div>
        </div>
      </form>
    </Modal>
);
}
