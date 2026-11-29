import {useTranslation} from 'react-i18next';
import type {Snapshot, Work} from '../types';

// correctness gate: the 待办 inbox renders the server's attention projection
// VERBATIM — it never computes any state client-side. It drops the old count row
// (5 non-actionable numbers) and lists only things the user can act on, each item
// opening the place to act: Works needing a decision / blocked, pending
// routines, and pending Bot persona proposals. Unread completed results stay on the bot-list badge. The server owns
// precedence; the client only renders.
export type Goto = {work: (w: Work) => void; pane: () => void};

const ACT = new Set(['needs_attention', 'blocked']); // the two buckets the user acts on

// The Works to act on. A live parent already rolls its child's state up (server
// projection), and the Inspector acts on the whole subtree, so a child whose parent is
// listed is reached through that parent instead of being listed twice.
function actionable(snap: Snapshot): Work[] {
  const listed = (snap.work || []).filter((w) => ACT.has(w.attention || ''));
  const ids = new Set(listed.map((w) => w.id));
  return listed.filter((w) => !w.parent_work_id || !ids.has(w.parent_work_id));
}

export function AttentionPanel({snap, goto}: {snap: Snapshot; goto: Goto}) {
  const {t} = useTranslation();
  const works = actionable(snap);
  const routines = (snap.routines || []).filter((r) => r.approval_state === 'pending');
  const proposals = (snap.bot_proposals || []).filter((p) => p.approval_state === 'pending');
  const botName = (id: string) => snap.bots.find((b) => b.id === id)?.name || id;
  const summary = snap.attention_summary;
  // "更多" only counts actionable Works beyond the loaded window — a count whose
  // filter matches what the Work pane can actually show. Unread results are not
  // part of this panel (they stay on the bot-list badge) and are not folded in.
  // Pending routines and Bot proposals are listed here and are already inside
  // needs_attention, so they are subtracted from the overflow.
  const more = summary ? Math.max(0, Number(summary.needs_attention ?? 0) + Number(summary.blocked ?? 0) - works.length - routines.length - proposals.length): 0;

  const empty = !works.length && !routines.length && !proposals.length && !more;
  const proposalLabel = (action?: string) => action === 'create' ? t('attention2.botCreate'): action === 'archive' ? t('attention2.botArchive'): t('attention2.botUpdate');
  return (
    <section id="attention-panel" data-testid="attention-panel" className="border-b border-line">
      <div className="px-4 pb-2 pt-3 text-xs font-semibold tracking-widest text-muted">{t('attention2.title')}</div>
      <div className="max-h-72 overflow-auto px-3 pb-3">
        {works.map((w) => (
          <button
            key={w.id} data-work={w.id} onClick={() => goto.work(w)}
            className="attn-item mt-1 block w-full rounded-lg border border-line bg-surface px-3 py-2 text-left hover:border-brand"
          >
            <span className={`text-xs font-medium ${w.attention === 'blocked' ? 'text-warn': 'text-brand'}`}>{w.attention === 'needs_attention' ? t('attention2.needsDecision'): t('attention2.blocked')}</span>
            <span className="text-xs text-muted"> · {botName(w.owner_bot_id)}</span>
            <span className="mt-0.5 block truncate text-sm">{w.goal || t('attention2.noGoal')}</span>
          </button>
))}
        {routines.map((r) => (
          <button
            key={r.id} data-routine={r.id} onClick={goto.pane}
            className="attn-item mt-1 block w-full rounded-lg border border-line bg-surface px-3 py-2 text-left hover:border-brand"
          >
            <span className="text-xs font-medium text-warn">{t('attention2.routinePending')}</span>
            <span className="mt-0.5 block truncate text-sm">{r.instruction || r.id}</span>
          </button>
))}
        {proposals.map((p) => (
          <button
            key={p.id} data-bot-proposal={p.id} data-target-bot={p.bot_id || undefined} data-target-name={p.target_name || undefined} data-proposed-name={p.name || ''} onClick={goto.pane}
            className="attn-item mt-1 block w-full rounded-lg border border-line bg-surface px-3 py-2 text-left hover:border-brand"
          >
            <span className="text-xs font-medium text-warn">{proposalLabel(p.action)}</span>
            {p.bot_id ? (
              <span className="mt-0.5 block break-all text-sm">{t('attention2.botProposalTarget', {name: p.target_name || ''})} · {p.bot_id}</span>
            ) : (
              <span className="mt-0.5 block text-sm">{p.name || p.id}</span>
            )}
            {p.bot_id ? (
              <>
                <span className="block text-xs">{t('workpane.botProposalNewName', {name: p.name || ''})}</span>
                <span className="block text-xs">{t('workpane.botRole')}{p.role}</span>
                <span className="block whitespace-pre-wrap text-xs">{t('workpane.botInstructions')}{p.instructions}</span>
                <span className="block text-xs text-muted">{t('workpane.botModel')}{p.model_profile_id}</span>
              </>
            ) : null}
          </button>
))}
        {more ? <button className="attn-more mt-2 text-xs text-brand hover:underline" onClick={goto.pane}>{t('attention2.more', {n: more})}</button>: null}
        {empty ? <p className="px-1 pt-1 text-sm text-muted">{t('attention2.empty')}</p>: null}
      </div>
    </section>
);
}
