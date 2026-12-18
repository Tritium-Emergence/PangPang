import {Modal} from './Modal';
import {useEffect, useState} from 'react';
import {useTranslation} from 'react-i18next';
import type {Store} from '../store';
import {api, ApiError, InvalidResponse} from '../api';
import {SettingsDialog} from './Setup';
import {clock, dateTime, friendlyError} from '../display';
import {shortVersion} from '../fileDisplay';
import {canUpgradeDevice as deviceUpgradeEligible, commitsDiffer, executionFactsFor, installationSetupTone, setupClickExpired} from '../pure';
import type {DreamingSettings, Host, HostLimits, InstallBuild} from '../types';

function shortHash(commit?: string | null) {
  if (!commit || commit === 'unknown') return '';
  return commit.length >= 7 ? commit.slice(0, 7) : commit;
}

function versionLabel(
  t: (key: string, opts?: Record<string, string>) => string,
  build?: {version?: string; commit?: string} | null,
) {
  const version = String(build?.version || '').trim();
  const commit = String(build?.commit || '').trim();
  const hash = shortHash(commit);
  if (!version && (!commit || commit === 'unknown')) return t('hosts.installVersionUnknown');
  return t('hosts.installVersion', {
    version: version || t('hosts.versionUnregistered'),
    hash: hash || t('hosts.versionHashUnknown'),
  });
}

function HostLimitsForm({host, store}: {host: Host; store: Store}) {
  const {t} = useTranslation();
  const limits = (host.limits || {}) as HostLimits;
  const cBounds = limits.concurrency_bounds || {min: 1, max: 16, default: 1};
  const tBounds = limits.timeout_bounds || {min: 30, max: 86400, default: 3600};
  const serverConcurrency = limits.max_concurrency == null ? '' : String(limits.max_concurrency);
  const serverTimeout = limits.timeout_s == null ? '' : String(limits.timeout_s);
  const [concurrency, setConcurrency] = useState(serverConcurrency);
  const [timeout, setTimeoutVal] = useState(serverTimeout);
  const [dirtyConcurrency, setDirtyConcurrency] = useState(false);
  const [dirtyTimeout, setDirtyTimeout] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!dirtyConcurrency) setConcurrency(serverConcurrency);
  }, [serverConcurrency, dirtyConcurrency]);
  useEffect(() => {
    if (!dirtyTimeout) setTimeoutVal(serverTimeout);
  }, [serverTimeout, dirtyTimeout]);

  async function save(ev: {preventDefault(): void}) {
    ev.preventDefault();
    const body: {max_concurrency?: number | null; timeout_s?: number | null} = {};
    if (dirtyConcurrency) {
      const cRaw = concurrency.trim();
      if (cRaw === '') body.max_concurrency = null;
      else {
        const n = Number(cRaw);
        if (!Number.isInteger(n) || n < cBounds.min || n > cBounds.max) {
          store.setNotice(t('hosts.invalidConcurrency'));
          return;
        }
        body.max_concurrency = n;
      }
    }
    if (dirtyTimeout) {
      const tRaw = timeout.trim();
      if (tRaw === '') body.timeout_s = null;
      else {
        const n = Number(tRaw);
        if (!Number.isInteger(n) || n < tBounds.min || n > tBounds.max) {
          store.setNotice(t('hosts.invalidTimeout'));
          return;
        }
        body.timeout_s = n;
      }
    }
    if (!('max_concurrency' in body) && !('timeout_s' in body)) {
      store.setNotice(t('hosts.noChanges'));
      return;
    }
    setSaving(true);
    try {
      const out = await api<{limits?: HostLimits}>(`hosts/${host.id}/limits`, body);
      const next = out?.limits || {};
      setConcurrency(next.max_concurrency == null ? '' : String(next.max_concurrency));
      setTimeoutVal(next.timeout_s == null ? '' : String(next.timeout_s));
      setDirtyConcurrency(false);
      setDirtyTimeout(false);
      store.setNotice(t('hosts.hostLimitsSaved'));
      await store.refresh();
    } catch (err: any) {
      store.setNotice(friendlyError(err) || t('hosts.saveFailedPrefix'));
    } finally {
      setSaving(false);
    }
  }

  return (
    <form
      id={`host-limits-${host.id}`}
      className="host-limits mt-3 flex flex-wrap items-end gap-3 rounded-lg border border-line bg-surface/40 p-3"
      onSubmit={(e) => { void save(e); }}
    >
      <div className="min-w-[10rem] flex-1">
        <p className="text-xs font-medium">{t('hosts.hostLimitsTitle')}</p>
        <p className="text-[11px] text-muted">{t('hosts.hostLimitsHint')}</p>
      </div>
      <label className="flex flex-col gap-1 text-xs text-muted">
        {t('hosts.concurrency')}
        <input
          id={`host-concurrency-${host.id}`}
          className="w-28 rounded-lg border border-line bg-raised px-2 py-1 text-sm text-ink"
          inputMode="numeric"
          min={cBounds.min}
          max={cBounds.max}
          step={1}
          value={concurrency}
          placeholder={t('hosts.hostConcurrencyPlaceholder', {default: String(cBounds.default)})}
          onChange={(e) => { setConcurrency(e.target.value); setDirtyConcurrency(true); }}
        />
      </label>
      <label className="flex flex-col gap-1 text-xs text-muted">
        {t('hosts.timeoutSeconds')}
        <input
          id={`host-timeout-${host.id}`}
          className="w-32 rounded-lg border border-line bg-raised px-2 py-1 text-sm text-ink"
          inputMode="numeric"
          min={tBounds.min}
          max={tBounds.max}
          step={1}
          value={timeout}
          placeholder={t('hosts.hostTimeoutPlaceholder', {default: String(tBounds.default)})}
          onChange={(e) => { setTimeoutVal(e.target.value); setDirtyTimeout(true); }}
        />
      </label>
      <button
        id={`host-limits-save-${host.id}`}
        type="submit"
        className="rounded-lg border border-line px-3 py-1.5 text-xs"
        disabled={saving}
      >{saving ? t('hosts.saving') : t('hosts.saveHostLimits')}</button>
    </form>
  );
}

function FileReceiveControl({host, device, store}: {host: Host; device?: {allow_file_receive?: boolean; online?: boolean; revoked?: boolean}; store: Store}) {
  const {t} = useTranslation();
  // Missing, false, or any other value is off — the same rule the connector enforces.
  const serverOn = device?.allow_file_receive === true;
  const [busy, setBusy] = useState(false);

  async function toggle(next: boolean) {
    setBusy(true);
    try {
      await api(`hosts/${host.id}/file-receive`, {allow: next});
      store.setNotice(t('hosts.fileReceiveSaved'));
      await store.refresh();
    } catch (err: any) {
      const code = err instanceof ApiError ? err.code : '';
      store.setNotice(code === 'connector_operation_pending'
        ? t('hosts.fileReceivePending')
        : friendlyError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <label
      className="mt-3 flex items-start gap-2 rounded-lg border border-line bg-surface/40 p-3 text-xs"
      title={t('hosts.allowFileReceiveHint')}
    >
      <input
        id={`host-file-receive-${host.id}`}
        data-testid="host-file-receive"
        className="mt-0.5"
        type="checkbox"
        checked={serverOn}
        disabled={busy}
        onChange={(e) => { void toggle(e.target.checked); }}
      />
      <span>
        <span className="font-medium text-ink">{t('hosts.allowFileReceive')}</span>
        <span className="mt-0.5 block text-[11px] text-muted">{t('hosts.allowFileReceiveHint')}</span>
      </span>
    </label>
  );
}

function DreamingForm({store}: {store: Store}) {
  const {t} = useTranslation();
  const dreaming = (store.snapshot?.dreaming || {
    enabled: false, installation_id: '', time: '02:00', timezone: 'Asia/Shanghai',
  }) as DreamingSettings;
  const executors = dreaming.executors || [];
  const [enabled, setEnabled] = useState(dreaming.enabled);
  const [executor, setExecutor] = useState(dreaming.installation_id || '');
  const [clock, setClock] = useState(dreaming.time || '02:00');
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (dirty) return;
    setEnabled(dreaming.enabled);
    setExecutor(dreaming.installation_id || '');
    setClock(dreaming.time || '02:00');
  }, [dreaming.enabled, dreaming.installation_id, dreaming.time, dirty]);

  async function save(ev: {preventDefault(): void}) {
    ev.preventDefault();
    const time = clock.trim();
    if (!/^\d{2}:\d{2}$/.test(time)) {
      store.setNotice(t('hosts.dreamingTimeInvalid'));
      return;
    }
    if (enabled && !executor) {
      store.setNotice(t('hosts.dreamingNeedExecutor'));
      return;
    }
    setSaving(true);
    try {
      await api('dreaming', {enabled, installation_id: executor, time});
      await store.refresh();
      setDirty(false);
      store.setNotice(t('hosts.dreamingSaved'));
    } catch (err: any) {
      store.setNotice(friendlyError(err) || t('hosts.saveFailedPrefix'));
    } finally {
      setSaving(false);
    }
  }

  return (
    <form id="dreaming-settings" className="mt-4 rounded-lg border border-line bg-surface/40 p-3" onSubmit={(e) => { void save(e); }}>
      <p className="text-xs font-medium">{t('hosts.dreamingTitle')}</p>
      <p className="text-[11px] text-muted">{t('hosts.dreamingHint')}</p>
      <div className="mt-2 flex flex-wrap items-end gap-3">
        <label className="flex items-center gap-2 text-xs">
          <input id="dreaming-enabled" type="checkbox" checked={enabled} onChange={(e) => { setEnabled(e.target.checked); setDirty(true); }} />
          {t('hosts.dreamingEnabled')}
        </label>
        <label className="flex flex-col gap-1 text-xs text-muted">
          {t('hosts.dreamingExecutor')}
          <select
            id="dreaming-executor"
            className="rounded-lg border border-line bg-raised px-2 py-1 text-sm text-ink"
            value={executor}
            onChange={(e) => { setExecutor(e.target.value); setDirty(true); }}
          >
            <option value="">{t('hosts.dreamingExecutorNone')}</option>
            {executors.map((item) => {
              const offered = item.local;
              return (
                <option key={item.id} value={item.id} disabled={!offered}>
                  {item.label} · {item.id}{offered ? '' : t('hosts.dreamingRemote')}
                </option>
              );
            })}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-muted">
          {t('hosts.dreamingTime')}
          <input
            id="dreaming-time"
            type="time"
            step={60}
            className="rounded-lg border border-line bg-raised px-2 py-1 text-sm text-ink"
            value={clock}
            onChange={(e) => { setClock(e.target.value); setDirty(true); }}
          />
        </label>
        <span className="pb-1 text-[11px] text-muted">{t('hosts.dreamingTimezone')}</span>
        <button id="dreaming-save" type="submit" className="rounded-lg border border-line px-3 py-1.5 text-sm" disabled={saving}>
          {saving ? t('hosts.saving') : t('hosts.dreamingSave')}
        </button>
      </div>
    </form>
  );
}

// Hosts view (#hosts-view): devices + their executors, the global-model settings
// entry, and device pairing. Reads server truth (hosts/devices/installations/probes);
// never derives readiness.
type CloudStep =
  | {phase: 'available' | 'latest' | 'verified'; base: string; boot?: string; target: string}
  | {phase: 'restarting' | 'unconfirmed'; boot?: string; target: string}
  | {phase: 'error'; reason: string};

// Lives with the authenticated shell so leaving My Computers cannot unlock
// another submission. A checkout can report the new SHA before it restarts.
export function useUpgradeState(store: Store) {
  const [busy, setBusy] = useState<string | null>(null);
  const [step, setStep] = useState<CloudStep | null>(null);
  const cloud = store.snapshot?.cloud_build;
  const refresh = store.refresh;

  useEffect(() => {
    if (!store.authed) {
      // A successor process has no old cookies. Retain only the read-only
      // verification tuple in this tab, never an actionable plan.
      if (step && step.phase !== 'restarting' && step.phase !== 'unconfirmed') setStep(null);
      setBusy(null);
      return;
    }
    if (!step || step.phase === 'error') return;
    if ('base' in step) {
      if (cloud?.source !== 'git' || cloud.commit !== step.base || cloud.boot_id !== step.boot) setStep(null);
      return;
    }
    if (cloud?.boot_id && step.boot && cloud.boot_id !== step.boot) {
      if (cloud.source === 'git' && cloud.commit === step.target) {
        setStep({phase: 'verified', base: step.target, target: step.target, boot: cloud.boot_id});
      } else if (step.phase === 'restarting') setStep({...step, phase: 'unconfirmed'});
    }
  }, [step, store.authed, cloud?.source, cloud?.boot_id, cloud?.commit]);

  useEffect(() => {
    if (step?.phase !== 'restarting' || !store.authed) return;
    // SSE may itself receive a 401 and never reopen. One delayed read
    // reaches the normal login gate even when no events arrive.
    const probe = window.setTimeout(() => void refresh('snapshot'), 5000);
    const timeout = window.setTimeout(() => setStep({...step, phase: 'unconfirmed'}), 45000);
    return () => { window.clearTimeout(probe); window.clearTimeout(timeout); };
  }, [step, store.authed, refresh]);

  return {busy, setBusy, step, setStep};
}

export function HostsView({store, upgrades}: {store: Store; upgrades: ReturnType<typeof useUpgradeState>}) {
  const {t} = useTranslation();
  const snap = store.snapshot!;
  const cloud = (snap.cloud_build || {}) as InstallBuild;
  const [savingLevel, setSavingLevel] = useState<string | null>(null);
  const [pairCode, setPairCode] = useState<string | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [scans, setScans] = useState<Record<string, {candidates?: Record<string, unknown>[]}>>({});
  const [scanBusy, setScanBusy] = useState<string | null>(null);
  const {busy, setBusy, step, setStep} = upgrades;
  const candidates = (snap.hosts || []).filter((host) =>
    deviceUpgradeEligible(host, snap.devices.find((device) => device.id === host.id), cloud.commit));
  const devicePending = snap.devices.some((device) => device.upgrade_pending);
  const upgrading = busy != null || devicePending || step?.phase === 'restarting';
  const git = cloud.source === 'git';
  const available = step?.phase === 'available' && step.base === cloud.commit && step.boot === cloud.boot_id;
  const validSha = (sha?: string): sha is string => typeof sha === 'string' && /^[0-9a-f]{40}$/i.test(sha);

  async function upgradeAllDevices() {
    if (upgrading || !candidates.length) return;
    const target = String(cloud.commit || '');
    if (!confirm(t('hosts.upgradeConfirmAll', {
      names: candidates.map((host) => host.name || host.id).join('\n'), sha: target,
    }))) return;
    setBusy('devices');
    try {
      const result = await api<{results: {name: string; status: string; code?: string; stage?: string}[]}>('devices/upgrade', {target_commit: target});
      const summary = result.results.map((row) => {
        const status = row.stage === 'cloud_preflight' ? t('hosts.batchCloudPreflight') : t('hosts.batchResult.' + row.status);
        return row.name + '：' + status + (row.code ? ' — ' + friendlyError(row.code, t) : '');
      }).join('；');
      store.setNotice(summary || t('hosts.upgradeNone'));
      await store.refresh();
    } catch (error) {
      store.setNotice(friendlyError(error));
    } finally {
      setBusy(null);
    }
  }

  async function upgradeCloud() {
    if (upgrading || !git || store.readFailed) return;
    if (!available) {
      setBusy('cloud-plan');
      setStep(null);
      try {
        const plan = await api<{tip_commit: string; current_commit: string; already_current: boolean}>('setup/upgrade-plan', {});
        const {tip_commit: target, current_commit: base} = plan;
        if (!validSha(target) || !validSha(base) || plan.already_current !== (base === target)) {
          setStep({phase: 'error', reason: 'invalid_response'});
        } else if (base !== cloud.commit) {
          setStep({phase: 'error', reason: 'cloud_upgrade_target_changed'});
          void store.refresh('snapshot');
        } else {
          setStep({phase: plan.already_current ? 'latest' : 'available', base, target, boot: cloud.boot_id});
        }
      } catch (e) {
        setStep({phase: 'error', reason: e instanceof ApiError ? e.code
          : e instanceof InvalidResponse ? 'invalid_response' : 'update_check_interrupted'});
      } finally {
        setBusy(null);
      }
      return;
    }

    const {base, target, boot} = step;
    setStep(null);
    if (!confirm(t('hosts.upgradeConfirmCloud', {sha: target}))) return;
    setBusy('cloud-upgrade');
    try {
      const result = await api<{status?: string; restarting?: boolean; commit?: string}>('setup/upgrade', {
        target_commit: target, expected_current: base,
      });
      if (result.commit === target && result.status === 'updated' && result.restarting === true) {
        setStep({phase: 'restarting', boot, target});
      } else if (result.commit === target && result.status === 'already_current') {
        setStep({phase: 'latest', base: target, boot, target});
        void store.refresh('snapshot');
      } else setStep({phase: 'unconfirmed', boot, target});
    } catch (e) {
      // An interrupted response may still have changed the checkout.
      if (e instanceof ApiError && e.status < 500) setStep({phase: 'error', reason: e.code});
      else setStep({phase: 'unconfirmed', boot, target});
    } finally {
      setBusy(null);
    }
  }

  async function upgradeDevice(host: Host) {
    if (upgrading) return;
    const target = String(cloud.commit || '');
    if (!/^[0-9a-f]{40}$/i.test(target)) {
      store.setNotice(t('hosts.upgradeNeedCommit'));
      return;
    }
    if (!confirm(t('hosts.upgradeConfirmDevice', {name: host.name || host.id, sha: target}))) return;
    setBusy('device:' + host.id);
    try {
      // The route now waits for the device's own command result, so a resolved
      // response is the result, not an enqueue receipt. Only the two shapes the
      // connector actually returns may claim success; anything else stays
      // "unconfirmed" rather than pretending it was queued.
      const result = await api<{status?: string; restarting?: boolean}>(`devices/${host.id}/upgrade`, {target_commit: target});
      if (result?.restarting || result?.status === 'updated') {
        store.setNotice(t('hosts.upgradeRestarting'));
      } else if (result?.status === 'already_current') {
        store.setNotice(t('hosts.upgradeCurrent'));
      } else {
        store.setNotice(t('hosts.upgradeUnconfirmed'));
      }
      await store.refresh();
    } catch (e: any) {
      // A pending wait says the result was not confirmed — not that the upgrade
      // failed; the durable command may still complete on the device.
      const code = e instanceof ApiError ? e.code : '';
      store.setNotice(code === 'connector_operation_pending'
        ? t('hosts.upgradePending')
        : friendlyError(e));
    } finally {
      setBusy(null);
    }
  }

  const cloudMismatchable = validSha(cloud.commit);
  function cloudStatus() {
    if (busy === 'cloud-plan') return t('hosts.checkingUpdate');
    if (busy === 'cloud-upgrade') return t('hosts.cloudApplying');
    if (step?.phase === 'restarting') return t('hosts.cloudRestart', {sha: shortHash(step.target)});
    if (step?.phase === 'unconfirmed') return t('hosts.cloudUnconfirmed');
    if (!git) return t(cloud.source === 'build' ? 'hosts.cloudPackage' : 'hosts.cloudUnknown');
    if (store.readFailed) return t('recovery.stale');
    if (devicePending || busy === 'devices' || busy?.startsWith('device:')) return t('hosts.devicePending');
    if (step?.phase === 'error') return t('hosts.cloudError', {reason: friendlyError(step.reason, t)});
    if (step?.phase === 'verified') return t('hosts.cloudVerified', {sha: shortHash(step.target)});
    if (step?.phase === 'latest') return t('hosts.cloudLatest');
    if (available) return t('hosts.cloudAvailable', {sha: shortHash(step.target)});
    return t('hosts.cloudCheckHint');
  }

  return (
    <section id="hosts-view" className="scroll-none flex-1 overflow-auto p-5">
      <section aria-labelledby="upgrade-title" className="mb-3 rounded-xl border border-line bg-raised p-4 [overflow-wrap:anywhere]">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0">
            <h2 id="upgrade-title" className="font-medium">{t('hosts.upgradeTitle')}</h2>
            <p id="cloud-version" className="mt-1 text-sm text-muted" title={cloud.commit}>
              {t('hosts.cloudServer')} · {versionLabel(t, cloud)}
              {cloud.ref && cloud.ref !== 'unknown' ? ' · ' + cloud.ref : ''}
            </p>
          </div>
          <button id="upgrade-cloud" type="button" aria-describedby="cloud-upgrade-status"
            className="min-h-11 rounded-lg bg-brand px-3 py-2 text-sm text-white disabled:opacity-50"
            disabled={!git || upgrading || store.readFailed} onClick={() => void upgradeCloud()}>
            {available || !git || busy === 'cloud-upgrade' || step?.phase === 'restarting'
              ? t('hosts.upgradeCloud') : t('hosts.checkUpdates')}
          </button>
        </div>
        <p id="cloud-upgrade-status" role="status" aria-live="polite"
          className={'mt-2 text-sm ' + (step?.phase === 'error' || step?.phase === 'unconfirmed' ? 'text-warn' : 'text-muted')}>
          {cloudStatus()}
        </p>
      </section>
      <div className="panel setup-panel-top rounded-xl border border-line bg-raised p-4">
        <h3 className="font-medium">{t('hosts.connectWorkspace')}</h3>
        <p className="text-sm text-muted">{t('hosts.connectWorkspaceDesc')}</p>
        <div id="models" className="model-line mt-2 text-sm text-muted">
          {(snap.models || []).map((m) => <p key={m.id}>{m.id} · {m.model || t('hosts.noModelSet')} · {m.configured ? t('hosts.endpointConfigured'): t('hosts.endpointUnconfigured')}</p>)}
        </div>
        <div className="setup-actions mt-2 flex gap-2">
          <button id="settings" className="rounded-lg border border-line px-3 py-1.5 text-sm" onClick={() => setShowSettings(true)}>{t('hosts.setGlobalModel')}</button>
          <button id="pair-device" className="rounded-lg bg-brand px-3 py-1.5 text-sm text-white" onClick={async () => {
            try { const r = await api<any>('setup/pairing', {}); setPairCode(r.code); } catch (e: any) { store.setNotice(friendlyError(e)); }
          }}>{t('hosts.connectNewComputer')}</button>
        </div>
        <DreamingForm store={store} />
      </div>

      <h2 className="mt-6 text-sm font-semibold tracking-widest text-muted">{t('hosts.myComputers')}</h2>
      <p className="mt-1 text-sm text-muted">{devicePending ? t('hosts.devicePending')
        : candidates.length ? t('hosts.deviceAlign') : !validSha(cloud.commit) ? t('hosts.upgradeNeedCommit')
        : t('hosts.deviceNoCandidates')}</p>
      <button id="upgrade-all-devices" type="button"
        className="mt-2 rounded-lg border border-line px-3 py-1.5 text-sm disabled:opacity-50"
        disabled={upgrading || !candidates.length} onClick={() => { void upgradeAllDevices(); }}>
        {busy === 'devices' ? t('hosts.upgradingDevices') : t('hosts.upgradeAllDevices')}
      </button>
      <div id="hosts" className="mt-2 space-y-3">
        {(snap.hosts || []).map((h) => {
          const device = (snap.devices || []).find((d) => d.id === h.id);
          const insts = (snap.installations || []).filter((e) => e.host_id === h.id);
          const statusText = h.transport === 'connector'
            ? (device?.revoked ? t('hosts.deviceRevoked'): (device?.online ? t('hosts.online'): t('hosts.offline')))
: t('hosts.localDevice');
          const inventory = h.transport === 'connector'
            ? (((snap.setup.inventory || []) as any[]).find((x) => x.id === h.id)?.items || []) as any[]
: [];
          const registered = new Set(insts.map((e) => String(e.adapter || '')));
          const unregistered = inventory.filter((x) => x.adapter && !registered.has(String(x.adapter)));
          const openSetup = (snap.setup.requests || [])
            .filter((r) => r.host_id === h.id && ['needs_approval', 'configuring'].includes(r.status));
          const pendingAdapters = new Set(openSetup
            .filter((r) => r.status === 'needs_approval' && !setupClickExpired(r.expires))
            .map((r) => String((r.proposal || {}).adapter || '')));
          const workingAdapters = new Set(openSetup
            .filter((r) => r.status === 'configuring')
            .map((r) => String((r.proposal || {}).adapter || '')));
          const deviceBuild = h.transport === 'local'
            ? cloud
            : {version: device?.version, commit: device?.commit};
          const mismatch = h.transport === 'connector'
            && cloudMismatchable
            && commitsDiffer(cloud.commit, device?.commit);
          const canUpgradeDevice = deviceUpgradeEligible(h, device, cloud.commit);
          // Both are "not a confirmed upgradable git checkout"; unknown must not
          // claim the install is definitely not git.
          const upgradeNotice = h.transport === 'connector' && device?.online && !device.revoked && !canUpgradeDevice
            ? (device.source === 'build' ? t('hosts.upgradeUnavailable')
              : device.source !== 'git' ? t('hosts.upgradeSourceUnknown')
              : !cloudMismatchable ? t('hosts.upgradeNeedCommit') : t('hosts.upgradeCurrent'))
            : null;
          return (
            <section key={h.id} className="device-section rounded-xl border border-line bg-raised p-4">
              <div className="device-head flex items-start justify-between gap-3">
                <div className="device-meta min-w-0">
                  <h3 className="device-name font-medium">{h.name || h.id}</h3>
                  <span className="device-os text-xs text-muted">{h.os || t('hosts.osUnregistered')}</span>
                  <p
                    className={`mt-1 text-xs ${mismatch ? 'text-warn' : 'text-muted'}`}
                    title={deviceBuild.commit && deviceBuild.commit !== 'unknown' ? deviceBuild.commit : undefined}
                  >
                    {versionLabel(t, deviceBuild)}
                    {mismatch ? ` · ${t('hosts.versionMismatch')}` : ''}
                  </p>
                  {upgradeNotice ? (
                    <p className="mt-1 text-xs text-muted" data-testid="device-upgrade-unavailable">{upgradeNotice}</p>
                  ) : null}
                </div>
                <div className="flex flex-wrap items-center justify-end gap-2">
                  <span className={`device-status text-xs ${device?.online || h.transport === 'local' ? 'text-good': 'text-muted'}`}>{statusText}{device?.last_seen ? <span title={dateTime(device.last_seen)}> · {t('hosts.asOf', {time: clock(device.last_seen)})}</span>: null}</span>
                  {h.transport === 'connector' ? (
                    <label className="flex items-center gap-1 text-xs text-muted" title={t('hosts.executionLevelHint')}>
                      {t('hosts.executionLevel')}
                      <select className="rounded-lg border border-line bg-raised px-1.5 py-1 text-xs" value={h.execution_level || 'L0'}
                        disabled={savingLevel !== null || device?.revoked === true}
                        aria-busy={savingLevel === h.id} onChange={async (e) => {
                        if (savingLevel !== null) return;
                        setSavingLevel(h.id);
                        try { await api(`hosts/${h.id}/execution-level`, {level: e.target.value}); await store.refresh(); }
                        catch (err: any) { store.setNotice(friendlyError(err)); }
                        finally { setSavingLevel(null); }
                      }}>{['L0', 'L1', 'L2'].map((lv) => <option key={lv} value={lv}>{lv}</option>)}</select>
                    </label>
): null}
                  {canUpgradeDevice ? (
                    <button
                      className="rounded-lg border border-line px-2 py-1 text-xs"
                      disabled={upgrading}
                      onClick={() => { void upgradeDevice(h); }}
                    >{t('hosts.upgradeDevice')}</button>
                  ) : null}
                  {h.transport === 'connector' && !device?.revoked ? (
                    <button className="rounded-lg border border-line-strong px-2 py-1 text-xs text-danger" onClick={async () => {
                      if (!confirm(t('hosts.revokeConfirm'))) return;
                      try { await api(`devices/${h.id}/revoke`, {}); await store.refresh(); }
                      catch (e: any) { store.setNotice(friendlyError(e)); }
                    }}>{t('hosts.revokeDevice')}</button>
): null}
                </div>
              </div>
              {h.transport === 'connector' ? (
                <FileReceiveControl host={h} device={device} store={store} />
              ) : null}
              <HostLimitsForm host={h} store={store} />
              <div className="exec-grid mt-2 grid grid-cols-1 gap-2 lg:grid-cols-2">
                {insts.length ? insts.map((e) => {
                  const probe = (snap.probes || []).find((p) => p.id === e.id);
                  const facts = executionFactsFor(snap.setup.capabilities, e.id as string);
                  const tone = installationSetupTone(facts, probe);
                  const version = shortVersion(probe?.version);
                  const statusText = tone === 'ready'
                    ? t('hosts.executorReady')
                    : tone === 'discovered_not_verified'
                      ? t('hosts.executorDiscovered')
                      : probe
                        ? t('hosts.executorUnavailable')
                        : t('hosts.notProbed');
                  const statusClass = tone === 'ready' ? 'text-good' : probe && tone !== 'discovered_not_verified' ? 'text-warn' : 'text-muted';
                  return (
                    <div key={e.id as string} className="panel rounded-lg border border-line p-3">
                      <h4 className="text-sm font-medium">{String(e.adapter || e.id)}</h4>
                      <p className={`text-xs ${statusClass}`} data-execution-verified={tone === 'ready' ? 'true' : tone === 'discovered_not_verified' ? 'false' : undefined}>
                        {statusText}{version ? ' · ' + version : ''}
                      </p>
                      <details className="mt-1 text-xs"><summary className="cursor-pointer text-muted">{t('workpane.viewDetail')}</summary>
                        <p className="mt-1 break-all">{e.id}</p>
                        <p className="whitespace-pre-wrap break-all">{probe?.version}</p>
                        <p className="whitespace-pre-wrap break-all">{probe?.reason}</p>
                      </details>
                      <button className="mt-1 text-xs text-brand" onClick={async () => { try { await api(`installations/${e.id}/probe`, {}); await store.refresh(); } catch (err: any) { store.setNotice(friendlyError(err)); } }}>{t('hosts.probeInstall')}</button>
                    </div>
);
                }): <p className="text-sm text-muted">{t('hosts.noExecutors')}</p>}
              </div>
              {h.transport === 'local' ? (
                <div className="mt-2" data-testid="local-builtin-scan">
                  <button type="button" data-testid="scan-local-builtins" className="text-xs text-brand disabled:opacity-50" disabled={scanBusy === h.id} onClick={async () => {
                    setScanBusy(h.id);
                    try {
                      const result = await api<{candidates?: Record<string, unknown>[]}>('setup/local-builtins/scan', {});
                      setScans((prev) => ({...prev, [h.id]: result}));
                    } catch (err: unknown) { store.setNotice(friendlyError(err)); }
                    finally { setScanBusy(null); }
                  }}>{t('hosts.scanLocal')}</button>
                  <p className="text-xs text-muted">{t('hosts.scanLocalHint')}</p>
                  {(scans[h.id]?.candidates || []).filter((row) => !row.registered || row.binary_changed || row.rejected).map((row) => (
                    <div key={String(row.adapter)} className="panel mt-1 rounded-lg border border-dashed border-line p-3" data-builtin={String(row.adapter)}>
                      <h4 className="text-sm font-medium">{String(row.adapter)}</h4>
                      <p className="break-all text-xs text-muted">{String(row.binary || '')}</p>
                      <p className="break-all text-xs text-muted">{Array.isArray(row.argv) ? row.argv.join(' ') : ''}</p>
                      <p className="break-all text-xs text-muted">{Array.isArray(row.allowed_roots) ? row.allowed_roots.join(', ') : ''}</p>
                      <p className="text-xs text-muted">{row.hash_verified ? t('hosts.hashVerified') : t('hosts.hashUnverified')}</p>
                      {row.binary_changed ? <p className="text-xs text-warn">{t('hosts.binaryChanged')}</p> : null}
                      {row.rejected ? <p className="text-xs text-warn">{t('hosts.scanRejected', {reason: String(row.rejected)})}</p> : (
                        <button type="button" className="mt-1 text-xs text-brand" data-testid={'stage-builtin-' + String(row.adapter)} disabled={scanBusy != null} onClick={async () => {
                          setScanBusy(h.id + ':' + String(row.adapter));
                          try {
                            await api('setup/local-builtins/stage', {adapter: row.adapter});
                            store.setNotice(t('hosts.scanStaged'));
                            await store.refresh();
                          } catch (err: unknown) { store.setNotice(friendlyError(err)); }
                          finally { setScanBusy(null); }
                        }}>{t('hosts.scanStage')}</button>
                      )}
                    </div>
                  ))}
                </div>
              ) : null}
              {unregistered.length ? (
                <div className="mt-2">
                  <p className="text-xs font-medium text-muted">{t('hosts.unregisteredExecutors')}</p>
                  <div className="mt-1 grid grid-cols-1 gap-2 lg:grid-cols-2">
                    {unregistered.map((x) => (
                      <div key={String(x.adapter)} className="panel rounded-lg border border-dashed border-line p-3">
                        <h4 className="text-sm font-medium">{String(x.adapter)}</h4>
                        <p className="text-xs text-muted">{shortVersion(x.version) || t('hosts.versionUnregistered')}</p>
                        <details className="text-xs"><summary className="cursor-pointer text-muted">{t('workpane.viewDetail')}</summary><p className="whitespace-pre-wrap break-all">{String(x.version || '')}</p></details>
                        {pendingAdapters.has(String(x.adapter)) ? (
                          <p className="mt-1 text-xs text-warn">{t('hosts.registerPending')}</p>
): workingAdapters.has(String(x.adapter)) ? (
                          <p className="mt-1 text-xs text-muted">{t('hosts.registerWorking')}</p>
): (
                          <>
                            <p className="mt-1 text-xs text-muted" data-testid="register-scope">{t('hosts.registerScope', {host: h.name || h.id, adapter: String(x.adapter)})}</p>
                            <button
                              className="mt-1 text-xs text-brand disabled:opacity-50"
                              data-testid="register-executor"
                              disabled={busy === 'register:' + h.id + ':' + String(x.adapter)}
                              onClick={async () => {
                                const adapter = String(x.adapter);
                                const key = 'register:' + h.id + ':' + adapter;
                                if (busy != null) return;
                                setBusy(key);
                                try {
                                  const created = await api<{status?: string}>('setup/request', {host_id: h.id, action: 'configure', adapter});
                                  store.setNotice(created?.status === 'already_registered' ? t('hosts.registerAlready') : t('hosts.registerStarted'));
                                  await store.refresh();
                                }
                                catch (err: unknown) { store.setNotice(friendlyError(err)); }
                                finally { setBusy(null); }
                              }}
                            >{t('hosts.registerExecutor')}</button>
                          </>
)}
                      </div>
))}
                  </div>
</div>
): null}
            </section>
);
        })}
      </div>

      {pairCode != null ? (
        <Modal id="pair-dialog" title={t('hosts.pairDialogTitle')} onClose={() => setPairCode(null)} className="pair-modal">
          <h2 className="text-lg font-semibold">{t('hosts.pairDialogTitle')}</h2>
          <p className="mt-1 text-sm text-muted">{t('hosts.pairDialogDesc')}</p>
          <pre id="pair-code" className="mt-2 rounded-lg bg-surface p-3 text-sm">{pairCode}</pre>
          <p className="text-xs text-muted">{t('hosts.pairCodeHint')}</p>
          <div className="mt-3 flex justify-end">
            <button id="pair-close" className="rounded-lg border border-line px-3 py-1.5 text-sm" onClick={() => setPairCode(null)}>{t('hosts.close')}</button>
          </div>
        </Modal>
): null}
      {showSettings ? <SettingsDialog store={store} onClose={() => setShowSettings(false)} />: null}
    </section>
);
}
