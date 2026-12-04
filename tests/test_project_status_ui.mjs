// Left-rail project group and overview machine summary, on the real production
// helpers (web-src/projectStatus.ts). Read-only projections over snapshot data.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import {
  displayProjectStatus, machineSummary, overviewProjects, sidebarProjects,
} from '../web-src/projectStatus.ts';

const p = (id, status) => (status === undefined ? {id} : {id, status});

test('missing or unknown status reads as 进行中', () => {
  assert.equal(displayProjectStatus({}), '进行中');
  assert.equal(displayProjectStatus({status: null}), '进行中');
  assert.equal(displayProjectStatus({status: '放弃'}), '进行中');
  assert.equal(displayProjectStatus({status: '阻塞'}), '阻塞');
});

test('sidebar shows 进行中 and 阻塞, keeps 暂停 after 进行中, hides 完成 and 归档', () => {
  // Creation order oldest -> newest.
  const projects = [
    p('a', '进行中'), p('b', '暂停'), p('c'), p('d', '完成'),
    p('e', '阻塞'), p('f', '归档'), p('g', '暂停'),
  ];
  const ids = sidebarProjects(projects).map((x) => x.id);
  assert.deepEqual(ids, ['c', 'a', 'e', 'g', 'b']);
  assert.ok(ids.includes('e'), '阻塞 appears');
  assert.ok(ids.indexOf('b') > ids.indexOf('a') && ids.indexOf('g') > ids.indexOf('c'), '暂停 not ahead of 进行中');
  assert.ok(!ids.includes('d') && !ids.includes('f'));
});

test('sidebar keeps newest-first order inside a status group and does not mutate input', () => {
  const projects = [p('old'), p('mid', '进行中'), p('new')];
  const copy = JSON.stringify(projects);
  assert.deepEqual(sidebarProjects(projects).map((x) => x.id), ['new', 'mid', 'old']);
  assert.equal(JSON.stringify(projects), copy);
});

test('reopened project returns to the sidebar; overview lists every project newest first', () => {
  const projects = [p('a', '归档'), p('b', '完成')];
  assert.deepEqual(sidebarProjects(projects), []);
  const reopened = [p('a', '进行中'), p('b', '完成')];
  assert.deepEqual(sidebarProjects(reopened).map((x) => x.id), ['a']);
  assert.deepEqual(overviewProjects(projects).map((x) => x.id), ['b', 'a']);
});

test('sidebar no longer reverses all projects', () => {
  const source = readFileSync(new URL('../web-src/components/Sidebar.tsx', import.meta.url), 'utf8');
  assert.ok(!/\(snap\.projects \|\| \[\]\)\]\.reverse\(\)/.test(source));
  assert.ok(source.includes('sidebarProjects('));
});

test('overview machine summary reads existing host, device, probe data', () => {
  const snap = {
    cloud_build: {version: '1.2.3', commit: 'abcdef1234567890'},
    hosts: [
      {id: 'local', name: '本机服务', transport: 'local'},
      {id: 'dev-1', name: 'Win', transport: 'connector'},
      {id: 'dev-2', name: 'Mac', transport: 'connector'},
    ],
    devices: [
      {id: 'dev-1', online: true, last_seen: 1_700_000_000, version: '1.2.2', commit: '1234567aaaa'},
      {id: 'dev-2', online: false, revoked: true},
    ],
    installations: [
      {id: 'codex@dev-1', host_id: 'dev-1'},
      {id: 'claude@dev-1', host_id: 'dev-1'},
      {id: 'pi@local', host_id: 'local'},
    ],
    probes: [
      {id: 'codex@dev-1', available: true, version: '0.9'},
      {id: 'claude@dev-1', available: false, reason: 'not found'},
    ],
    setup: {capabilities: [{capability: 'executor', state: 'ready', detail: {executor_evidence: [
      {installation_id: 'codex@dev-1', discovered: true, execution_verified: true},
    ]}}]},
  };
  const before = JSON.stringify(snap);
  const rows = machineSummary(snap);
  assert.equal(JSON.stringify(snap), before, 'summary does not mutate snapshot');
  assert.deepEqual(rows.map((r) => [r.id, r.presence]), [['local', 'local'], ['dev-1', 'online'], ['dev-2', 'revoked']]);
  assert.equal(rows[1].lastSeen, 1_700_000_000);
  assert.deepEqual(rows[0].build, {version: '1.2.3', commit: 'abcdef1234567890'});
  assert.deepEqual(rows[1].build, {version: '1.2.2', commit: '1234567aaaa'});
  assert.deepEqual(rows[1].executors.map((e) => [e.id, e.tone]), [
    ['codex@dev-1', 'ready'], ['claude@dev-1', 'unavailable'],
  ]);
  assert.deepEqual(rows[0].executors.map((e) => [e.id, e.tone]), [['pi@local', 'not_probed']]);
  assert.deepEqual(rows[2].executors, []);
});

test('overview adds no monitoring endpoint and renders no raw JSON', () => {
  const http = readFileSync(new URL('../pangpang/http.py', import.meta.url), 'utf8');
  assert.ok(!/overview|monitor|telemetry/i.test(http.replace(/projects"\] and parts\[2\] == "status"/g, '')));
  const panel = readFileSync(new URL('../web-src/components/OverviewPanel.tsx', import.meta.url), 'utf8');
  assert.ok(!panel.includes('JSON.stringify'));
  assert.ok(!/api\(/.test(panel.replace(/api\(`projects\/\$\{projectId\}\/status`/g, '')), 'panel only posts the user status change');
});
