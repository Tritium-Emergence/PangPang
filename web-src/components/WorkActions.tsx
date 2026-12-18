import {useState} from 'react';
import {useTranslation} from 'react-i18next';
import type {Store} from '../store';
import type {BotProposal, Claim, Routine, Task, Work} from '../types';
import {ReviewDialog} from './ReviewDialog';
import {api, InvalidResponse} from '../api';
import {RunPreview} from './RunPreview';
import {ApprovalButtons} from './ApprovalButtons';
import {activitySummary, displayedReachability, operatorStatement, progressPhaseText} from '../pure';
import {attentionLabel, taskLabel, exchangeLabel, dateTime, scheduleText, friendlyError, checkpointView} from '../display';
import {Facts, Created, Value} from './Facts';
import {Modal} from './Modal';

const checkpointLabels = (tr: (k: string) => string) => ({phase: tr('work.checkpoint.phase'), summary: tr('work.checkpoint.summary'), completed: tr('work.checkpoint.completed'), next_actions: tr('work.checkpoint.next_actions'), blocked_on: tr('work.checkpoint.blocked_on')});
export function WorkDetail({work, store, onClose}: {work: Work; store: Store; onClose: () => void}) {
  const {t: tr} = useTranslation();
  const snap = store.snapshot!;
  const related = snap.exchanges.filter((x) => [x.work_id, x.source_work_id, x.target_work_id].includes(work.id));
  const name = (id?: string) => snap.bots.find((b) => b.id === id)?.name || id || '?';
  return <Modal id="work-detail-dialog" title={tr('workpane.workDetail')} onClose={onClose}>
    <h2 className="font-semibold">{tr('workpane.workDetail')} · {name(work.owner_bot_id)}</h2>
    <p className="text-xs text-muted">{tr(attentionLabel[work.attention || 'unknown'] ?? 'attention.unknown')}</p>
    {work.attention === 'working' && progressPhaseText(work.progress_phase, tr) ? <p data-testid="work-progress-phase" className="text-xs text-warn">{progressPhaseText(work.progress_phase, tr)}</p>: null}
    <Created at={work.created} />
    <h3 className="mt-3 text-sm font-semibold">{tr('workpane.fullRequirement')}</h3><p className="text-sm">{work.goal || tr('workpane.none')}</p>
    <Facts value={checkpointView(work.checkpoint, tr)} labels={checkpointLabels(tr)} />
    {related.length ? <section><h3 className="mt-3 text-sm font-semibold">{tr('workpane.botMessages')}</h3>{related.map((ex) => <div key={ex.id} className="mt-2 rounded border border-line p-2 text-sm"><p>{name(ex.source_bot_id)} → {name(ex.target_bot_id)} · {ex.status && exchangeLabel[ex.status] ? tr(exchangeLabel[ex.status]): ex.status}</p><p>{ex.summary || ex.request}</p><details><summary>{tr('workpane.exchangeDetails')}</summary><Value value={ex} /></details></div>)}</section>: null}
    <button id="work-detail-close" type="button" className="mt-4 rounded border border-line px-3 py-1" onClick={onClose}>{tr('workpane.close')}</button>
  </Modal>;
}

function ArtifactWarnings({receipt}: {receipt: unknown}) {
  const {t} = useTranslation();
  if (!receipt || typeof receipt !== 'object') return null;
  const {output_warnings: warnings, artifacts} = receipt as Record<string, unknown>;
  return <>
    {Array.isArray(warnings) && warnings.slice(0, 20).map((w, i) => {
      if (w?.issue !== 'artifact_too_large' || w.limit !== 8 * 1024 * 1024 ||
          !Number.isSafeInteger(w.size) || w.size <= w.limit) return null;
      const name = typeof w.output === 'string' && /^[^\\/\x00-\x1f:\u202a-\u202e\u2066-\u2069]{1,120}$/u.test(w.output)
        ? w.output : t('filePreview.unknown');
      return <p key={i} className="mt-1 break-words text-sm text-warn">{t('workpane.artifactTooLarge', {name, size:w.size})}</p>;
    })}
    {Array.isArray(artifacts) && artifacts.some(a => a?.snapshot_error) && <p className="mt-1 text-sm text-warn">{t('workpane.snapshotFailed')}</p>}
  </>;
}

export function TaskPanel({t, store}: {t: Task; store: Store}) {
  const {t: tr} = useTranslation();
  const activity = activitySummary(t, tr);
  const note = operatorStatement(t);
  const phase = displayedReachability(t);
  const phaseText = phase === 'unreachable' || phase === 'dispatched' ? progressPhaseText(phase, tr) : null;
  return (
    <div className="panel task rounded-xl border border-line bg-raised p-4" data-status={t.status} data-task={t.id} tabIndex={-1}>
      <div className="flex items-center justify-between">
        <span className="text-xs font-medium">{phaseText || (taskLabel[t.status] ? tr(taskLabel[t.status]): t.status)}</span>
        <span className="text-xs text-muted">{t.installation_id} · {t.host_id}</span>
      </div>
      <p className="mt-1 line-clamp-2 text-sm">{(t.prompt || '').slice(0, 160)}</p>
      <Created at={t.created} />
      <ArtifactWarnings receipt={t.receipt} />
      {activity ? <p className="mt-1 text-xs text-muted" data-activity-status={t.status}>{activity}</p> : null}
      {note ? <p className="mt-1 text-xs" data-testid="operator-resolve-note"><span className="font-medium text-warn">{tr('workpane.operatorResolveNoteLabel')}</span><span className="mt-0.5 block whitespace-pre-wrap text-muted">{note}</span></p> : null}
      <details className="mt-2"><summary className="cursor-pointer text-xs text-brand">{tr('workpane.viewTaskAndLogs')}</summary><Value value={{id: t.id, route: t.route, inputs: t.inputs, outputs: t.outputs, receipt: t.receipt, error: t.error}} /></details>
      {t.status === 'unknown' ? <p className="mt-1 text-xs text-warn">{tr('workpane.workspaceIsolatedFull')}</p>: null}
      {t.error ? <p className="mt-1 text-xs text-warn">{friendlyError(t.error, tr)}</p>: null}
      {t.error === 'executor_cleanup_unsupported' ? <SupervisionFix task={t} store={store} />: null}
      <RunPreview task={t} />
      <div className="mt-2 flex flex-wrap gap-2">
        {t.status === 'awaiting_approval' ? <ApprovalButtons task={t} store={store} single={tr('workpane.approveExecution')} /> : null}
        {!['succeeded', 'failed', 'cancelled'].includes(t.status) ? <Act label={tr('workpane.cancel')} run={() => api(`tasks/${t.id}/cancel`, {})} store={store} ghost />: null}
        {['unknown', 'running', 'cancel_requested'].includes(t.status) ? <Act ghost label={tr('workpane.reconcile')} run={() => api(`tasks/${t.id}/reconcile`, {})} store={store} />: null}
        {t.status === 'unknown' ? <RecoveryActions task={t} store={store} />: null}
        {['failed', 'cancelled'].includes(t.status) && !t.dreaming ? <Act label={tr('workpane.retry')} run={() => api(`tasks/${t.id}/retry`, {})} store={store} />: null}
      </div>
    </div>
);
}

// Supervision rejection used to be a dead end — the code alone
// told the user nothing about where or what. This panel is the "where and what":
// per-device level fix (connector only; local/ssh follow the coordinator flag)
// plus the device-side consent command (the cloud can never record it for you).
function SupervisionFix({task, store}: {task: Task; store: Store}) {
  const {t: tr} = useTranslation();
  const [copied, setCopied] = useState(false);
  const host = (store.snapshot!.hosts || []).find((h) => h.id === task.host_id);
  const level = host?.execution_level || 'L0';
  const consentCommand = 'python -m pangpang.consent accept --data <connector data dir>';
  return (
    <div className="mt-2 rounded-lg border border-line bg-surface p-3 text-xs" data-testid="supervision-fix">
      <p className="font-medium text-warn">{tr('workpane.supervisionWhy')}</p>
      {host?.transport === 'connector' && level !== 'L0' ? (
        <div className="mt-2">
          <p className="text-muted">{tr('workpane.supervisionLevelHint', {level})}</p>
          <div className="mt-1"><Act label={tr('workpane.supervisionEnableL0')} store={store} run={() => api(`hosts/${task.host_id}/execution-level`, {level: 'L0'})} /></div>
        </div>
): null}
      <p className="mt-2 text-muted">{tr('workpane.supervisionConsentHint')}</p>
      <div className="mt-1 flex items-center gap-2">
        <code className="rounded border border-line bg-raised px-1.5 py-0.5">{consentCommand}</code>
        <button className="text-brand" onClick={() => { navigator.clipboard?.writeText(consentCommand).then(() => setCopied(true), () => {}); }}>{copied ? tr('workpane.copied'): tr('workpane.copy')}</button>
      </div>
      <p className="mt-1 text-muted">{tr('workpane.supervisionThenRetry')}</p>
    </div>
);
}

// Bot persona card. The button sends the snapshot digest of this version.
// Nothing is written until that digest still matches.
export function BotProposalCard({p, store}: {p: BotProposal; store: Store}) {
  const {t: tr} = useTranslation();
  const [saving, setSaving] = useState(false);
  const [review, setReview] = useState<BotProposal | null>(null);
  const kind = p.action === 'create' ? tr('workpane.botProposalCreate')
    : p.action === 'archive' ? tr('workpane.botProposalArchive') : tr('workpane.botProposalUpdate');
  const targeted = p.action !== 'create' && !!p.bot_id;
  const title = targeted ? (p.target_name || p.bot_id) : (p.name || p.id);
  return <div className="panel rounded-xl border border-line bg-raised p-4" tabIndex={-1} data-bot-proposal-card={p.id} data-target-bot={p.bot_id || undefined} data-target-name={targeted ? (p.target_name || '') : undefined} data-proposed-name={p.name || ''}>
    <h4 className="font-medium">{title}</h4>
    <p className="text-xs text-warn">{kind}</p>
    <button type="button" className="mt-2 rounded-lg border border-line px-3 py-1.5 text-sm" onClick={() => setReview({...p})}>{tr('workpane.reviewAndApprove')}</button>
    {review ? <Modal id="bot-proposal-review" title={tr('workpane.botProposals')} onClose={() => setReview(null)}>
      <h3 className="font-medium">{title} · {kind}</h3>
      {targeted ? <p className="mt-2 break-all text-xs text-muted">{tr('workpane.botProposalTargetId', {id: review.bot_id})}</p> : null}
      <p className="mt-2 text-sm">{tr('workpane.botProposalNewName', {name: review.name || ''})}</p>
      <p className="mt-2 whitespace-pre-wrap break-words text-sm">{tr('workpane.botRole')}{review.role}</p>
      <p className="mt-2 whitespace-pre-wrap break-words text-sm" data-testid="proposal-full-instructions">{tr('workpane.botInstructions')}{review.instructions}</p>
      <p className="mt-2 text-xs text-muted">{tr('workpane.botModel')}{review.model_profile_id}</p>
      <p className="mt-2 text-xs text-warn">{tr('workpane.botProposalNote')}</p>
      {review.action === 'update' ? <p className="mt-1 text-xs text-warn">{tr('workpane.botProposalReplaceNote')}</p> : null}
      <button type="button" className="mt-3 rounded-lg bg-brand px-3 py-1.5 text-sm text-white disabled:opacity-50" disabled={saving} onClick={async () => {
        setSaving(true);
        try {
          await api('bot-proposals/' + review.id + '/approve', {digest: review.approval_digest});
          store.setNotice(null);
          await store.refresh();
          setReview(null);
        } catch (err) { store.setNotice(friendlyError(err)); }
        finally { setSaving(false); }
      }}>{tr('workpane.approveBotVersion')}</button>
      <button type="button" className="ml-2 rounded-lg border border-line px-3 py-1.5 text-sm" onClick={() => setReview(null)}>{tr('workpane.close')}</button>
    </Modal> : null}
  </div>;
}

// Routine card. Authority is shown truthfully: grant_write defaults OFF and the UI
// NEVER says "只读". approval sends the exact digest + envelope.
export function RoutineCard({r, store, timezone}: {r: Routine; store: Store; timezone?: string}) {
  const {t: tr} = useTranslation();
  const [grant, setGrant] = useState(false);
  const pending = r.approval_state !== 'approved';
  const authorityText = r.authority?.grant_write === true
    ? tr('workpane.authorityGranted')
: tr('workpane.authorityNotGranted');
  return (
    <div className="panel routine rounded-xl border border-line bg-raised p-4">
      <h4 className="font-medium">{r.owner_policy?.name || r.owner_bot_id}</h4>
      <p className="mt-1 line-clamp-2 text-sm">{r.instruction}</p>
      <details className="mt-1 text-xs"><summary className="cursor-pointer text-brand">{tr('workpane.viewDetail')}</summary>
        <p className="mt-2 whitespace-pre-wrap break-words">{r.instruction}</p>
        <p className="mt-2 whitespace-pre-wrap break-words">{tr('workpane.botRole')}{r.owner_policy?.role}</p>
        <p className="whitespace-pre-wrap break-words">{tr('workpane.botInstructions')}{r.owner_policy?.instructions}</p>
      </details>
      <p className="text-xs text-muted">{pending ? tr('workpane.pendingApproval'): r.active ? tr('workpane.pendingTrigger'): r.schedule?.type === 'one-shot' && (r.last_run_at || r.last_manual_run_at) ? tr('workpane.triggered'): tr('workpane.paused')}</p>
      <p className="mt-1 text-xs text-muted">{scheduleText(r, tr)}</p>
      <p className="text-xs text-muted">{tr('workpane.nextRun')}{dateTime(r.next_run_at, timezone)} · {tr('workpane.lastRun')}{dateTime(r.last_run_at || r.last_manual_run_at, timezone)}{timezone ? ' · '+timezone : ''}</p>
      {r.authority?.required_host_id ? <p className="text-xs text-muted">{tr('workpane.requiredHost')}{r.authority.required_host_id}</p>: null}
      {r.authority?.required_installation_id ? <p className="text-xs text-muted">{tr('workpane.requiredInstallation')}{r.authority.required_installation_id}</p>: null}
      {pending ? (
        <>
          <p className="mt-1 text-xs text-warn">{tr('workpane.pendingApprovalNote')}</p>
          <label className="mt-2 flex items-center gap-2 text-xs">
            <input type="checkbox" checked={grant} onChange={(e) => setGrant(e.target.checked)} />
            {tr('workpane.grantWriteLabel')}
          </label>
          <div className="mt-2">
            <Act label={tr('workpane.approveAndEnable')} store={store} run={() => {
              const env: Record<string, unknown> = {};
              for (const k of ['required_host_id', 'required_installation_id'] as const) if (r.authority?.[k]) env[k] = r.authority[k];
              return api(`routines/${r.id}/approve`, {digest: r.approval_digest, authority: {...env, grant_write: grant === true}});
            }} />
          </div>
        </>
): (
        <>
          <p className="mt-1 text-xs text-muted">{authorityText}</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <Act label={tr('workpane.runNow')} store={store} run={() => api(`routines/${r.id}/run`, {})} />
            <Act ghost label={r.active ? tr('workpane.pause'): tr('workpane.resume')} store={store} run={() => api(`routines/${r.id}/${r.active ? 'pause': 'resume'}`, {})} />
          </div>
        </>
)}
    </div>
);
}

export function Act({label, run, store, ghost}: {label: string; run: () => Promise<unknown>; store: Store; ghost?: boolean}) {
  return (
    <button
      className={`rounded-lg px-3 py-1.5 text-sm ${ghost ? 'border border-line text-muted': 'bg-brand text-white'}`}
      onClick={async (e) => {
        const b = e.currentTarget; b.disabled = true;
        try { await run(); store.setNotice(null); await store.refresh(); }
        catch (err: any) { store.setNotice(friendlyError(err)); }
        finally { b.disabled = false; }
      }}
    >{label}</button>
);
}

type EvidenceTarget = {claim: Claim; task?: never; resolution?: never} |
  {task: Task; resolution: 'confirmed_never_started' | 'confirmed_stopped'; claim?: never};

export function EvidenceAction({store, task, resolution, claim}: {store: Store} & EvidenceTarget) {
  const {t: tr} = useTranslation();
  const [evidence, setEvidence] = useState<string | null>(null);
  const never = resolution === 'confirmed_never_started';
  const title = claim ? tr('workpane.submitAndRelease') : never ? tr('workpane.confirmNeverStarted') : tr('workpane.confirmStopped');
  const question = claim ? tr('workpane.claimConfirm') : never ? tr('workpane.recoveryConfirmNeverStarted') : tr('workpane.recoveryConfirmStopped');
  const note = evidence?.trim() || '';
  const submit = async () => {
    const result = claim
      ? await api('claims/' + encodeURIComponent(claim.id) + '/resolve', {confirmed_stopped: true, evidence: note})
      : await api('tasks/' + encodeURIComponent(task.id) + '/resolve', {resolution, evidence: note});
    const pending = !claim && result.status === 'unknown' && result.resolution_status === 'awaiting_device_receipt';
    if (result.id !== (claim || task).id || (!pending && result.status !== (claim ? 'released' : 'cancelled'))) throw new InvalidResponse();
    store.setNotice(pending ? tr('workpane.awaitingReceipt') : null);
    await store.refresh();
  };
  return <>
    <button type="button" className="rounded-lg border border-line px-3 py-2 text-sm" onClick={() => setEvidence('')}>{title}</button>
    {evidence !== null && <ReviewDialog title={title} question={question} valid={[...note].length >= 10} close={() => setEvidence(null)} submit={submit}>
      <p className="break-all">{claim ? claim.key || claim.id : [task.host_id, task.id].filter(Boolean).join(' · ')}</p>
      <label className="block">{claim ? tr('workpane.claimEvidencePrompt') : tr('workpane.recoveryEvidencePrompt', {label: tr('workpane.operatorResolveNoteLabel')})}
        <textarea autoFocus rows={4} value={evidence} className="mt-2 block w-full rounded-lg border border-line p-2 text-base" onChange={e => setEvidence(e.target.value)} />
      </label>
    </ReviewDialog>}
  </>;
}

export function RecoveryActions({task, store}: {task: Task; store: Store}) {
  const {t} = useTranslation();
  const host = store.snapshot?.hosts.find(h => h.id === task.host_id);
  const device = store.snapshot?.devices?.find(d => d.id === task.host_id);
  const reason = task.unknown_reason;
  const explanation = reason === 'receipt_missing' || reason === 'process_gone' ? t('workpane.receiptMissing')
    : reason === 'executor_launch_unconfirmed' || reason === 'start_denied_indeterminate' ? t('workpane.launchUncertain')
    : reason === 'execution_overran_deadline' ? t('workpane.overDeadline') : t('workpane.evidenceMissing');
  return <div className="mt-2 space-y-2 break-words text-sm">
    <p>{host?.name || task.host_id || t('filePreview.unknown')} · {explanation}</p>
    {device?.revoked ? <p>{t('workpane.hostRevoked')}</p> : device?.online === false && <p>{t('workpane.hostOffline')}</p>}
    {task.operator_resolution_requested ? <p role="status">{t('workpane.awaitingReceipt')}</p> :
      <div className="flex flex-wrap gap-2">{(['confirmed_never_started', 'confirmed_stopped'] as const).map(resolution =>
        <EvidenceAction key={resolution} store={store} task={task} resolution={resolution} />)}</div>}
  </div>;
}
