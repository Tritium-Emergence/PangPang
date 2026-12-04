// Project status display and the left-rail project group. The stored status is
// one of five Chinese values; a project without one reads as 进行中 and is only
// written when the user changes it. Read-only projections: nothing here writes.
import {executionFactsFor, installationSetupTone} from './pure.ts';
import type {Device, Host, InstallBuild, Installation, Probe, Setup} from './types';

export const PROJECT_STATUSES = ['进行中', '暂停', '阻塞', '完成', '归档'] as const;
export type ProjectStatus = typeof PROJECT_STATUSES[number];

export const PROJECT_STATUS_LABEL_KEY: Record<ProjectStatus, string> = {
  进行中: 'projectStatus.active',
  暂停: 'projectStatus.paused',
  阻塞: 'projectStatus.blocked',
  完成: 'projectStatus.done',
  归档: 'projectStatus.archived',
};

export function displayProjectStatus(project: {status?: string | null}): ProjectStatus {
  const status = project.status;
  return (PROJECT_STATUSES as readonly string[]).includes(status || '') ? status as ProjectStatus : '进行中';
}

export function isTerminalProjectStatus(status: ProjectStatus): boolean {
  return status === '完成' || status === '归档';
}

// Left rail: 进行中 and 阻塞 first, 暂停 after them, 完成/归档 hidden until reopened.
// Within a group the existing newest-first order (reverse of creation order) stays.
const SIDEBAR_RANK: Record<ProjectStatus, number | null> = {
  进行中: 0,
  阻塞: 1,
  暂停: 2,
  完成: null,
  归档: null,
};

export function sidebarProjects<T extends {status?: string | null}>(projects: readonly T[]): T[] {
  return [...projects].reverse()
    .map((project, index) => ({project, index, rank: SIDEBAR_RANK[displayProjectStatus(project)]}))
    .filter((row): row is {project: T; index: number; rank: number} => row.rank != null)
    .sort((a, b) => a.rank - b.rank || a.index - b.index)
    .map((row) => row.project);
}

// Overview: every project, newest first, so 完成/归档 can be found and reopened.
export function overviewProjects<T>(projects: readonly T[]): T[] {
  return [...projects].reverse();
}

export type MachinePresence = 'online' | 'offline' | 'local' | 'revoked';
export type ExecutorTone = 'ready' | 'discovered_not_verified' | 'unavailable' | 'not_probed';

export interface MachineSummaryRow {
  id: string;
  name: string;
  presence: MachinePresence;
  lastSeen?: number;
  build: {version?: string; commit?: string};
  executors: {id: string; tone: ExecutorTone; version?: string; reason?: string}[];
}

export interface MachineSummaryInput {
  hosts?: readonly Host[];
  devices?: readonly Device[];
  installations?: readonly Installation[];
  probes?: readonly Probe[];
  cloud_build?: InstallBuild;
  setup?: Pick<Setup, 'capabilities'>;
}

// Top-of-overview machine summary. Pure read of the snapshot fields the
// 「我的电脑」 page already shows; same presence and executor-tone rules.
export function machineSummary(snap: MachineSummaryInput): MachineSummaryRow[] {
  const cloud = snap.cloud_build || {};
  return (snap.hosts || []).map((host) => {
    const device = (snap.devices || []).find((d) => d.id === host.id);
    const presence: MachinePresence = host.transport === 'connector'
      ? (device?.revoked ? 'revoked' : device?.online ? 'online' : 'offline')
      : 'local';
    const build = host.transport === 'local'
      ? {version: cloud.version, commit: cloud.commit}
      : {version: device?.version, commit: device?.commit};
    const executors = (snap.installations || []).filter((e) => e.host_id === host.id).map((installation) => {
      const id = String(installation.id);
      const probe = (snap.probes || []).find((p) => p.id === id);
      const tone = installationSetupTone(executionFactsFor(snap.setup?.capabilities, id), probe);
      const executorTone: ExecutorTone = tone === 'ready' ? 'ready'
        : tone === 'discovered_not_verified' ? 'discovered_not_verified'
          : probe ? 'unavailable' : 'not_probed';
      return {id, tone: executorTone, version: probe?.version, reason: probe?.reason};
    });
    const row: MachineSummaryRow = {id: host.id, name: host.name || host.id, presence, build, executors};
    if (device?.last_seen) row.lastSeen = device.last_seen;
    return row;
  });
}
