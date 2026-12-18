// Shared helpers for the studio behavior contracts. Not a spec (filename lacks
// ".spec.") so Playwright never collects it. Helpers anchor on server truth
// (/api/v1/snapshot) + stable ids/testids/roles so they survive the shell.
import {expect} from '@playwright/test';

export const TOKEN = 'browser-access-token-32-characters';
export const BOT = {main: '胖胖', aux: '文字编辑', notify: '通知测试', approval: '审批测试', recovery: '恢复测试', cancel: '取消测试'};

export async function login(page) {
  // Pin zh-CN so the existing specs' Chinese assertions are stable regardless of
  // the test browser's language. i18n reads this key before first render.
  await page.addInitScript(() => localStorage.setItem('pangpang.uiLocale.v1', 'zh-CN'));
  await page.goto('/');
  await page.locator('#token').fill(TOKEN);
  await page.locator('#login-form button').click();
  await expect(page.locator('#bot-list .bot-item').first()).toBeVisible({timeout: 20000});
}

export function snapshot(page) {
  return page.evaluate(async () => (await fetch('/api/v1/snapshot', {credentials: 'same-origin'})).json());
}

export async function selectBot(page, name) {
  await page.locator('#bot-list .bot-item', {hasText: name}).click();
  await expect(page.locator('#bot-name')).toHaveText(name, {timeout: 10000});
}

export async function gotoWork(page) {
  await page.locator('[data-view="work"]').click();
  await expect(page.locator('#work-view')).toBeVisible();
  // Legacy contracts inspect execution controls/artifacts explicitly. The new
  // main calendar starts compact; expose those secondary sections for the test.
  for (const section of await page.locator('.work-secondary').all()) {
    if ((await section.getAttribute('open')) === null) await section.locator(':scope > summary').click();
  }
}

export async function showWorkCalendar(page) {
  const tab = page.locator('[data-work-tab="calendar"]');
  if (await tab.count() && (await tab.getAttribute('aria-pressed')) !== 'true') await tab.click();
  await expect(page.locator('#work-calendar')).toBeVisible();
}

export async function openCalendarDetail(page, goal, type='work') {
  await showWorkCalendar(page);
  await page.getByRole('button', {name:'按工作',exact:true}).click();
  await page.getByLabel('工作类型',{exact:true}).selectOption(type);
  const list=page.locator('#work-grid');
  await expect(page.getByRole('status').filter({hasText:'正在读取'})).toHaveCount(0);
  for(let i=0;i<30;i++) {
    const row=list.locator('.wc-row',{hasText:goal}).first();
    if(await row.count()) {await row.locator('.wc-row-name > button').click();await expect(page.locator('#work-calendar-detail')).toBeVisible();return page.locator('#work-calendar-detail');}
    const next=list.getByRole('button',{name:'下一页',exact:true});
    if(!(await next.count())||await next.isDisabled())break;
    await next.click();
    await expect(page.getByRole('status').filter({hasText:'正在读取'})).toHaveCount(0);
  }
  throw new Error('Work was not found: '+goal);
}
export const openWorkDetail = (page,goal) => openCalendarDetail(page,goal,'work');
export async function continueWork(page, goal) {
  const detail=await openWorkDetail(page,goal);
  await detail.getByRole('button',{name:'继续此工作',exact:true}).click();
}

// Wait until a bot has no runnable turn, so a spec that measures/sends is not
// racing background seed turns still being drained by the fixture runtime.
export async function waitQuiet(page, botId) {
  await expect.poll(async () => {
    const s = await snapshot(page);
    return (s.turns || []).filter(t => t.bot_id === botId && ['queued', 'running', 'starting'].includes(t.status)).length;
  }, {timeout: 30000}).toBe(0);
}

// A real server mutation that emits an SSE /events tick (the production background-
// refresh trigger). Issued as an in-page same-origin fetch (like the app itself), so
// the browser attaches Origin + cookie and the CSRF/Origin gate accepts it. There is
// no notification panel (unread surfaces as a bot-list badge). Opening a chat does
// not mark notifications read, so an explicit read goes through the real API.
export async function markNotificationRead(page, id) {
  const status = await page.evaluate(async (nid) => {
    const r = await fetch('/api/v1/notifications/' + nid + '/read', {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', 'Idempotency-Key': crypto.randomUUID()}, body: '{}',
    });
    return r.status;
  }, id);
  if (status !== 200) throw new Error('read failed ' + status);
}
