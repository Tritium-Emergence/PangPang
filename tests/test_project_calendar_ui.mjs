// Overview 28-day calendar projection (web-src/projectCalendar.ts) and where the
// target-date editor and calendar cards live.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import {
  addDays, calendarDays, calendarGrid, dateInZone, isTargetDate, mondayIndex,
} from '../web-src/projectCalendar.ts';

const read = (path) => readFileSync(new URL('../' + path, import.meta.url), 'utf8');

test('window is 4 weeks starting Monday of the current week and includes today', () => {
  // 2026-12-04 is a Friday.
  assert.equal(mondayIndex('2026-12-04'), 4);
  const days = calendarDays('2026-12-04');
  assert.equal(days.length, 28);
  assert.equal(days[0], '2026-11-30');
  assert.equal(days[27], '2026-12-27');
  assert.ok(days.includes('2026-12-04'));
  // A Monday starts the window; a Sunday is the last day of the first week.
  assert.equal(calendarDays('2026-11-30')[0], '2026-11-30');
  assert.equal(calendarDays('2026-12-06')[0], '2026-11-30');
  assert.equal(mondayIndex('2026-12-06'), 6);
  // Month and year rollover.
  assert.equal(addDays('2026-12-31', 1), '2027-01-01');
  assert.equal(addDays('2028-03-01', -1), '2028-02-29');
});

test('today follows the deployment local date (Asia/Shanghai), not UTC', () => {
  // 2026-12-03 17:30 UTC is 2026-12-04 01:30 in Shanghai.
  const earlyShanghai = Date.UTC(2026, 11, 3, 17, 30);
  assert.equal(new Date(earlyShanghai).toISOString().slice(0, 10), '2026-12-03');
  assert.equal(dateInZone(earlyShanghai), '2026-12-04');
  // 2026-12-04 15:59 UTC is still 2026-12-04 in Shanghai; 16:00 UTC is 12-05.
  assert.equal(dateInZone(Date.UTC(2026, 11, 4, 15, 59)), '2026-12-04');
  assert.equal(dateInZone(Date.UTC(2026, 11, 4, 16, 0)), '2026-12-05');
  const grid = calendarGrid([], dateInZone(earlyShanghai));
  assert.deepEqual(grid.filter((d) => d.today).map((d) => d.date), ['2026-12-04']);
});

test('a dated project appears on its day with its current status; missing status is 进行中', () => {
  const projects = [
    {id: 'a', title: 'A', target_date: '2026-12-04', status: '阻塞'},
    {id: 'b', title: 'B', target_date: '2026-12-04'},
    {id: 'c', title: 'C', target_date: '2026-12-20', status: '暂停'},
  ];
  const grid = calendarGrid(projects, '2026-12-04');
  const day = (date) => grid.find((d) => d.date === date);
  assert.deepEqual(day('2026-12-04').cards.map((c) => [c.project.id, c.status]), [['a', '阻塞'], ['b', '进行中']]);
  assert.deepEqual(day('2026-12-20').cards.map((c) => [c.project.id, c.status]), [['c', '暂停']]);
  assert.equal(grid.reduce((n, d) => n + d.cards.length, 0), 3);
});

test('a project with no date, or an invalid date, does not appear on the grid', () => {
  const projects = [
    {id: 'none'},
    {id: 'null', target_date: null},
    {id: 'empty', target_date: ''},
    {id: 'datetime', target_date: '2026-12-04T00:00:00Z'},
    {id: 'bad', target_date: '2026-02-30'},
  ];
  const grid = calendarGrid(projects, '2026-12-04');
  assert.equal(grid.length, 28);
  assert.equal(grid.reduce((n, d) => n + d.cards.length, 0), 0);
  for (const bad of ['2026-12-04T00:00:00Z', '2026-02-30', '20261204', '', null, 20261204]) {
    assert.equal(isTargetDate(bad), false, String(bad));
  }
  assert.equal(isTargetDate('2028-02-29'), true);
  assert.equal(isTargetDate('0001-01-01'), true);
  assert.equal(isTargetDate('0099-12-31'), true);
  assert.equal(isTargetDate('0000-01-01'), false);
  assert.equal(addDays('0099-12-31', 1), '0100-01-01');
});

test('a date outside the 28-day window is not shown and gets no extra lane', () => {
  const grid = calendarGrid([{id: 'far', target_date: '2027-03-01'}, {id: 'past', target_date: '2026-11-29'}], '2026-12-04');
  assert.equal(grid.length, 28);
  assert.equal(grid.reduce((n, d) => n + d.cards.length, 0), 0);
});

test('changing status only changes the current card label; no old status stays on a past day', () => {
  const before = [{id: 'a', target_date: '2026-12-01', status: '进行中'}];
  const after = [{id: 'a', target_date: '2026-12-01', status: '完成'}];
  const labels = (projects) => calendarGrid(projects, '2026-12-04')
    .flatMap((d) => d.cards.map((c) => [d.date, c.project.id, c.status]));
  assert.deepEqual(labels(before), [['2026-12-01', 'a', '进行中']]);
  assert.deepEqual(labels(after), [['2026-12-01', 'a', '完成']]);
});

test('dates are not derived from Work titles or activity', () => {
  const projects = [{id: 'a', title: '2026-12-10 发布'}];
  const grid = calendarGrid(projects, '2026-12-04');
  assert.equal(grid.reduce((n, d) => n + d.cards.length, 0), 0);
  const source = read('web-src/projectCalendar.ts');
  assert.ok(!/\bwork\b/i.test(source.replace(/Work titles, activity, or deliveries/g, '')));
});

test('calendar card opens the existing project room; editor is on the project page', () => {
  const panel = read('web-src/components/OverviewPanel.tsx');
  assert.ok(panel.includes('<ProjectCalendar store={store} />'));
  assert.ok(/store\.selectProject\(projectId\);\s*\(window as any\)\.__gotoChat\?\.\(\)/.test(panel));
  assert.ok(!panel.includes('target-date'), 'overview has no date editor');
  const app = read('web-src/App.tsx');
  assert.ok(app.includes('{project ? <ProjectTargetDate key={project.id} project={project} store={store} /> : null}'));
  const editor = read('web-src/components/ProjectTargetDate.tsx');
  assert.ok(editor.includes('type="date"'));
  assert.ok(editor.includes('projects/${project.id}/target-date'));
});
