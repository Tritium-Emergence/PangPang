import {useEffect, useState} from 'react';
import {useTranslation} from 'react-i18next';
import type {Store} from '../store';
import {api} from '../api';
import {clock, dateTime, friendlyError} from '../display';
import {
  PROJECT_STATUSES, PROJECT_STATUS_LABEL_KEY, displayProjectStatus, isTerminalProjectStatus,
  machineSummary, overviewProjects, type MachineSummaryRow, type ProjectStatus,
} from '../projectStatus';
import {calendarGrid, dateInZone} from '../projectCalendar';

function shortHash(commit?: string | null) {
  if (!commit || commit === 'unknown') return '';
  return commit.length >= 7 ? commit.slice(0, 7) : commit;
}

function MachineRow({row}: {row: MachineSummaryRow}) {
  const {t} = useTranslation();
  const presence = row.presence === 'local' ? t('hosts.localDevice')
    : row.presence === 'revoked' ? t('hosts.deviceRevoked')
      : row.presence === 'online' ? t('hosts.online') : t('hosts.offline');
  const version = String(row.build.version || '').trim();
  const commit = String(row.build.commit || '').trim();
  const hash = shortHash(commit);
  const versionText = !version && (!commit || commit === 'unknown')
    ? t('hosts.installVersionUnknown')
    : t('hosts.installVersion', {version: version || t('hosts.versionUnregistered'), hash: hash || t('hosts.versionHashUnknown')});
  const online = row.presence === 'online' || row.presence === 'local';
  return (
    <li className="overview-machine flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm" data-machine={row.id}>
      <span className="font-medium">{row.name}</span>
      <span className={`text-xs ${online ? 'text-good' : 'text-muted'}`} data-presence={row.presence}>
        {presence}
        {row.lastSeen ? <span title={dateTime(row.lastSeen)}> · {t('hosts.asOf', {time: clock(row.lastSeen)})}</span> : null}
      </span>
      <span className="text-xs text-muted" title={commit && commit !== 'unknown' ? commit : undefined}>{versionText}</span>
      <span className="text-xs text-muted">
        {row.executors.length ? row.executors.map((executor) => {
          const executorVersion = String(executor.version || t('hosts.versionUnregistered'));
          const text = executor.tone === 'ready' ? t('hosts.readyVerified', {version: executorVersion})
            : executor.tone === 'discovered_not_verified' ? t('hosts.discoveredNotVerified', {version: executorVersion})
              : executor.tone === 'unavailable' ? t('hosts.unavailable', {reason: String(executor.reason || '').slice(0, 60)})
                : t('hosts.notProbed');
          return <span key={executor.id} className="mr-2" data-executor={executor.id} data-executor-tone={executor.tone}>{executor.id} · {text}</span>;
        }) : t('hosts.noExecutors')}
      </span>
    </li>
  );
}

function ProjectStatusControl({projectId, status, store}: {projectId: string; status: ProjectStatus; store: Store}) {
  const {t} = useTranslation();
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const send = async (body: Record<string, unknown>) => {
    if (busy) return;
    setBusy(true);
    try {
      const trimmed = reason.trim();
      await api(`projects/${projectId}/status`, trimmed ? {...body, reason: trimmed} : body);
      setReason('');
      await store.refresh();
    } catch (e: unknown) {
      store.setNotice(friendlyError(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <span className="flex flex-wrap items-center gap-2">
      <select
        aria-label={t('projectStatus.change')}
        className="rounded-lg border border-line bg-raised px-1.5 py-1 text-xs"
        value={status}
        disabled={busy}
        onChange={(e) => { if (e.target.value !== status) void send({status: e.target.value}); }}
      >
        {PROJECT_STATUSES.map((value) => <option key={value} value={value}>{t(PROJECT_STATUS_LABEL_KEY[value])}</option>)}
      </select>
      <input
        aria-label={t('projectStatus.reason')}
        placeholder={t('projectStatus.reason')}
        value={reason}
        maxLength={500}
        onChange={(e) => setReason(e.target.value)}
        className="w-32 rounded-lg border border-line bg-raised px-1.5 py-1 text-xs"
      />
      {isTerminalProjectStatus(status) ? (
        <button className="rounded-lg border border-line px-2 py-1 text-xs" disabled={busy} onClick={() => void send({reopen: true})}>
          {t('projectStatus.reopen')}
        </button>
      ) : null}
    </span>
  );
}

// The deployment's local date, refreshed when it rolls over (checked each minute).
function useDeploymentToday(): string {
  const [today, setToday] = useState(() => dateInZone(Date.now()));
  useEffect(() => {
    const timer = window.setInterval(() => {
      const next = dateInZone(Date.now());
      setToday((prev) => (prev === next ? prev : next));
    }, 60_000);
    return () => window.clearInterval(timer);
  }, []);
  return today;
}

// Opens the project room, the same place a left-rail project card opens.
function openProjectRoom(store: Store, projectId: string) {
  store.selectProject(projectId);
  (window as any).__gotoChat?.();
}

function ProjectCalendar({store}: {store: Store}) {
  const {t} = useTranslation();
  const today = useDeploymentToday();
  const grid = calendarGrid(store.snapshot!.projects || [], today);
  const weekdays = t('overview.weekdays').split(' ');
  return (
    <div id="overview-calendar" className="mt-1 overflow-x-auto">
      <div className="grid min-w-[42rem] grid-cols-7 gap-1">
        {weekdays.map((label, i) => (
          <div key={i} className="px-1 text-center text-xs text-muted">{label}</div>
        ))}
        {grid.map((day) => (
          <div
            key={day.date}
            data-calendar-day={day.date}
            data-today={day.today ? 'true' : undefined}
            className={`min-h-[4.5rem] rounded-lg border p-1 ${day.today ? 'border-brand bg-surface' : 'border-line'}`}
          >
            <div className="flex items-baseline justify-between text-xs text-muted">
              <span>{Number(day.date.slice(5, 7))}/{Number(day.date.slice(8, 10))}</span>
              {day.today ? <span className="text-brand">{t('overview.today')}</span> : null}
            </div>
            <div className="mt-1 space-y-1">
              {day.cards.map(({project, status}) => (
                <button
                  key={project.id}
                  type="button"
                  data-calendar-project={project.id}
                  title={t('overview.openProject')}
                  className="block w-full rounded-md border border-line bg-raised px-1.5 py-1 text-left text-xs hover:bg-surface"
                  onClick={() => openProjectRoom(store, project.id)}
                >
                  <span className="block truncate font-medium">{project.title}</span>
                  <span className="text-muted" data-project-status={status}>{t(PROJECT_STATUS_LABEL_KEY[status])}</span>
                </button>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

// Overview at the top of 工作与产物: machines currently connected (read from the
// same snapshot fields as 我的电脑) and every project's user-set status.
export function OverviewPanel({store}: {store: Store}) {
  const {t} = useTranslation();
  const snap = store.snapshot!;
  const machines = machineSummary(snap);
  const projects = overviewProjects(snap.projects || []);
  return (
    <section id="overview-panel" className="rounded-xl border border-line bg-raised p-4">
      <h3 className="text-sm font-semibold tracking-widest text-muted">{t('overview.title')}</h3>
      <p className="mt-3 text-xs font-medium text-muted">{t('overview.machines')}</p>
      {machines.length ? (
        <ul id="overview-machines" className="mt-1 space-y-1">
          {machines.map((row) => <MachineRow key={row.id} row={row} />)}
        </ul>
      ) : <p className="mt-1 text-sm text-muted">{t('overview.noMachines')}</p>}
      <p className="mt-3 text-xs font-medium text-muted">{t('overview.projects')}</p>
      {projects.length ? (
        <ul id="overview-projects" className="mt-1 space-y-1">
          {projects.map((project) => {
            const status = displayProjectStatus(project);
            return (
              <li key={project.id} className="overview-project flex flex-wrap items-center gap-x-3 gap-y-1 text-sm" data-project={project.id}>
                <span className="font-medium">{project.title}</span>
                <span className="rounded-full border border-line px-2 text-xs" data-project-status={status}>{t(PROJECT_STATUS_LABEL_KEY[status])}</span>
                <ProjectStatusControl projectId={project.id} status={status} store={store} />
              </li>
            );
          })}
        </ul>
      ) : <p className="mt-1 text-sm text-muted">{t('projectStatus.noProjects')}</p>}
      <p className="mt-3 text-xs font-medium text-muted">{t('overview.calendar')}</p>
      <ProjectCalendar store={store} />
    </section>
  );
}
