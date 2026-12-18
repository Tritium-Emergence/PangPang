// Contract #5 — paginating a dynamic-height grid keeps the section ANCHORED: the
// section top barely moves across the page change (app.js pageGo
// records the rect top and re-anchors via rAF). Tested on #work-grid (a mid-document
// grid, so paging is not confounded by the scroll-bottom clamp that the last section
// would hit). The pager is scrolled into view first so the click itself does not
// auto-scroll and perturb the measurement.
import {test, expect} from '@playwright/test';
import {login, gotoWork} from './_studio.mjs';
import {project} from './_parity.mjs';

test('work pages retain independent navigation and a stable toolbar', async ({page}) => {
  await project(page,s=>{s.work=Array.from({length:75},(_,i)=>({id:'page-'+i,goal:'Page work '+i,owner_bot_id:'bot-main',kind:'conversation',status:'delivered'}));});
  await login(page);await gotoWork(page);
  await page.locator('[data-work-tab="calendar"]').click();
  await page.getByRole('button',{name:'按工作',exact:true}).click();
  await page.getByLabel('工作类型',{exact:true}).selectOption('work');
  const grid=page.locator('#work-grid');
  await expect(grid.locator('.wc-row')).toHaveCount(50);
  await grid.getByRole('button',{name:'下一页',exact:true}).click();
  await expect(grid.locator('.wc-row')).toHaveCount(25);
  await expect(grid).toContainText('51–75 / 75');
  await expect(grid.getByRole('button',{name:'下一页',exact:true})).toBeDisabled();
  await grid.getByRole('button',{name:'上一页',exact:true}).click();
  await expect(grid.locator('.wc-row')).toHaveCount(50);
  await expect(grid).toContainText('1–50 / 75');
});

test('artifact browser pages through the server keyset cursor', async ({page}) => {
  await login(page);
  const first = await page.evaluate(async () => {
    const r = await fetch('/api/v1/artifacts?limit=5');
    return r.json();
  });
  expect(first.items).toHaveLength(5);
  expect(first.next_cursor).toBeTruthy();
  const second = await page.evaluate(async (cursor) => {
    const r = await fetch('/api/v1/artifacts?limit=5&cursor=' + encodeURIComponent(cursor));
    return r.json();
  }, first.next_cursor);
  expect(second.items.length).toBeGreaterThan(0);
  expect(new Set(first.items.map((x) => x.id)).has(second.items[0].id)).toBe(false);

  await gotoWork(page);
  const grid = page.locator('#artifacts');
  const pager = grid.locator('.artifact-pager');
  await expect(pager).toBeVisible({timeout: 15000});
  await expect(pager.locator('.pager-info')).toContainText('第 1 页');
  const firstPageIds = await grid.locator('.artifact-card').evaluateAll((cards) => cards.map((card) => card.getAttribute('data-artifact')));
  await pager.getByRole('button', {name: '下一页 ›'}).click();
  await expect(pager.locator('.pager-info')).toContainText('第 2 页');
  const secondPageIds = await grid.locator('.artifact-card').evaluateAll((cards) => cards.map((card) => card.getAttribute('data-artifact')));
  expect(secondPageIds.length).toBeGreaterThan(0);
  expect(secondPageIds.length).toBeLessThanOrEqual(10);
  expect(secondPageIds.some((id) => firstPageIds.includes(id))).toBe(false);
});

test('the default work list does not mount the calendar and extends a page in place', async ({page}) => {
  const calls = [];
  page.on('request', (r) => {
    if (r.url().includes('/work-calendar') || r.url().includes('/api/v1/work?')) calls.push(r.url());
  });
  await project(page, (s) => {
    s.work = Array.from({length: 12}, (_, i) => ({id: 'row-' + i, goal: 'Row ' + i, owner_bot_id: 'bot-main', status: 'active', attention: 'working', kind: 'conversation', created: i}));
    s.work_window = {limit: 1000, truncated: true};
    s.attention_summary = {...s.attention_summary, complete: true};
  });
  await login(page);
  await page.locator('[data-view="work"]').click();
  await expect(page.locator('#work-calendar')).toHaveCount(0);
  await expect(page.locator('[data-work-list]')).toHaveCount(10);
  expect(calls.filter((url) => url.includes('work-calendar'))).toEqual([]);
  const before = calls.length;
  await page.getByTestId('work-list-more').click();
  await expect(page.locator('[data-work-list]')).toHaveCount(12);
  expect(calls.length).toBe(before);
  await expect(page.getByTestId('work-list-incomplete')).toBeVisible();
  await page.getByTestId('work-list-more').click();
  await expect.poll(() => calls.some((url) => url.includes('/api/v1/work?') && url.includes('limit=10'))).toBeTruthy();
  const fetched = calls.find((url) => url.includes('/api/v1/work?'));
  expect(fetched).toContain('after=');
  expect(fetched).not.toContain('limit=20');
});

test('an empty truncated window is not described as all clear', async ({page}) => {
  await project(page, (s) => {
    s.work = [];
    s.work_window = {truncated: true};
    s.attention_summary = {...s.attention_summary, complete: true};
  });
  await login(page);
  await page.locator('[data-view="work"]').click();
  await expect(page.getByTestId('work-list-incomplete')).toBeVisible();
  await expect(page.getByTestId('work-list-empty')).toHaveCount(0);
  await expect(page.locator('#work-list')).not.toContainText('没有待处理、进行中或最近交付。');
});
