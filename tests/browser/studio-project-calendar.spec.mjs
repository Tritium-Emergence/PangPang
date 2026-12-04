import {test, expect} from '@playwright/test';
import {login, gotoWork, snapshot} from './_studio.mjs';
import {project} from './_parity.mjs';
test.afterEach(async ({page}) => {await page.unrouteAll({behavior:'ignoreErrors'});});
const day = (page, date) => page.locator('[data-calendar-date="' + date + '"]');
const month = page => page.getByLabel('选择月份', {exact: true});
async function setup(page, projects = []) {
  await page.clock.install({time: new Date('2026-12-03T17:30:00Z')});
  await project(page, s => {s.projects = projects.map(p => ({owner_bot_id:'bot-main', member_bot_ids:['bot-main'], ...p}));});
  await page.route('**/api/v1/projects/*/messages', r => r.fulfill({json:[]}));
  await login(page);
  if (await page.locator('#nav-toggle').isVisible()) await page.locator('#nav-toggle').click();
  await gotoWork(page);
}
test('empty calendar supports selection, month navigation, leap year and today', async ({page}) => {
  await setup(page);
  await expect(page.locator('[data-calendar-day]')).toHaveCount(42);
  await expect(page.locator('[data-today="true"]')).toHaveAttribute('data-calendar-day','2026-12-04');
  await day(page,'2026-12-15').click();
  await expect(page.locator('#calendar-day-detail')).toHaveAttribute('data-date','2026-12-15');
  await expect(page.locator('#calendar-day-detail')).toContainText('当天还没有安排项目');
  await page.getByRole('button',{name:'下个月',exact:true}).click();
  await expect(month(page)).toHaveValue('2027-01');
  await page.getByRole('button',{name:'上个月',exact:true}).click();
  await expect(month(page)).toHaveValue('2026-12');
  await month(page).fill('2028-02');
  await day(page,'2028-02-29').click();
  await expect(page.locator('#calendar-day-detail')).toHaveAttribute('data-date','2028-02-29');
  await page.getByRole('button',{name:'今天',exact:true}).click();
  await expect(month(page)).toHaveValue('2026-12');
  await expect(day(page,'2026-12-04')).toHaveAttribute('aria-pressed','true');
});
test('keyboard selection crosses month and year with focused destination', async ({page}) => {
  await setup(page);
  await day(page,'2026-11-30').click();
  await expect(month(page)).toHaveValue('2026-11');
  await expect(day(page,'2026-11-30')).toBeFocused();
  await page.keyboard.press('ArrowRight');
  await expect(day(page,'2026-12-01')).toBeFocused();
  await day(page,'2026-12-31').click();
  await page.keyboard.press('ArrowRight');
  await expect(month(page)).toHaveValue('2027-01');
  await expect(day(page,'2027-01-01')).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(day(page,'2027-01-08')).toBeFocused();
  await page.keyboard.press('Home');
  await expect(day(page,'2027-01-04')).toBeFocused();
  await page.keyboard.press('End');
  await expect(day(page,'2027-01-10')).toBeFocused();
});
test('day agenda includes all five projects and opens the third project', async ({page}) => {
  const projects = ['进行中','暂停','阻塞','完成','归档'].map((status,i) => ({id:'calendar-' + i,title:'Project ' + i,status,target_date:'2026-12-04'}));
  await setup(page,projects);
  await expect(page.locator('[data-calendar-project]')).toHaveCount(2);
  await expect(page.locator('[data-calendar-agenda-project]')).toHaveCount(5);
  for (const {status} of projects) await expect(page.locator('#calendar-day-detail [data-project-status="' + status + '"]')).toBeVisible();
  await page.locator('[data-calendar-agenda-project="calendar-2"]').click();
  await expect(page.locator('#bot-name')).toHaveText('Project 2');
  await expect(page.locator('#project-target-date input')).toHaveValue('2026-12-04');
});
test('selected date requires confirmation and persists through real API and reload', async ({page}) => {
  await page.clock.install({time:new Date('2026-12-03T17:30:00Z')});
  await login(page);
  const created = await page.evaluate(async () => {
    const r = await fetch('/api/v1/projects',{method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':crypto.randomUUID()},body:JSON.stringify({bot_id:'bot-main',title:'Calendar persistence'})});
    if (!r.ok) throw new Error('create failed: ' + r.status);
    return r.json();
  });
  await page.reload();
  const writes = [];
  page.on('request',r => {if(r.method()==='POST' && r.url().endsWith('/target-date')) writes.push(r.postDataJSON());});
  const schedule = async () => {
    await gotoWork(page);
    await month(page).fill('2027-02');
    await day(page,'2027-02-15').click();
    await page.getByLabel('选择要安排的项目',{exact:true}).selectOption(created.id);
    await page.getByRole('button',{name:'进入项目设置日期',exact:true}).click();
  };
  await schedule();
  const editor = page.locator('#project-target-date');
  const confirm = editor.getByRole('button',{name:'将目标日期设为 2027-02-15',exact:true});
  await expect(confirm).toBeVisible();
  expect(writes).toEqual([]);
  await editor.getByRole('button',{name:'取消',exact:true}).click();
  expect(writes).toEqual([]);
  expect((await snapshot(page)).projects.find(p=>p.id===created.id).target_date).toBeFalsy();
  await schedule();
  await confirm.click();
  await expect(editor.locator('input')).toHaveValue('2027-02-15');
  expect(writes).toEqual([{target_date:'2027-02-15'}]);
  expect((await snapshot(page)).projects.find(p=>p.id===created.id).target_date).toBe('2027-02-15');
  await page.reload();
  await gotoWork(page);
  await month(page).fill('2027-02');
  await day(page,'2027-02-15').click();
  await page.locator('[data-calendar-agenda-project="' + created.id + '"]').click();
  await expect(editor.locator('input')).toHaveValue('2027-02-15');
  await editor.locator('input').fill('2027-02-18');
  await expect(editor.locator('input')).toHaveValue('2027-02-18');
  await editor.getByRole('button',{name:'清除',exact:true}).click();
  await expect(editor.locator('input')).toHaveValue('');
  expect((await snapshot(page)).projects.find(p=>p.id===created.id).target_date).toBeFalsy();
});
test('failed save retains proposed date for retry and same room accepts new date', async ({page}) => {
  await setup(page,[{id:'retry-date',title:'Retry date'}]);
  await page.route('**/api/v1/projects/retry-date/target-date',r=>r.fulfill({status:500,json:{error:'internal_error'}}));
  const schedule = async date => {
    await gotoWork(page);
    await day(page,date).click();
    await page.getByLabel('选择要安排的项目',{exact:true}).selectOption('retry-date');
    await page.getByRole('button',{name:'进入项目设置日期',exact:true}).click();
  };
  await schedule('2026-12-15');
  const confirm = page.getByRole('button',{name:'将目标日期设为 2026-12-15',exact:true});
  await confirm.click();
  await expect(page.locator('#notice')).toBeVisible();
  await expect(confirm).toBeEnabled();
  await expect(page.locator('#project-target-date input')).toHaveValue('');
  await schedule('2026-12-16');
  await expect(page.getByRole('button',{name:'将目标日期设为 2026-12-16',exact:true})).toBeVisible();
  await expect(confirm).toHaveCount(0);
});
test('pending date save survives A to B to A navigation and preserves the newer suggestion', async ({page}) => {
  const p = {id:'race-a',title:'Project A'}, q = {id:'race-b',title:'Project B'};
  await setup(page,[p,q]);
  let release;
  const pending = new Promise(resolve => {release=resolve;});
  const writes = [];
  await page.route('**/api/v1/projects/race-a/target-date',async r => {
    const date = r.request().postDataJSON().target_date;
    writes.push(date);
    if(writes.length===1) await pending;
    p.target_date=date;
    await r.fulfill({json:p});
  });
  const schedule = async (id,date) => {
    await gotoWork(page);
    await day(page,date).click();
    await page.getByLabel('选择要安排的项目',{exact:true}).selectOption(id);
    await page.getByRole('button',{name:'进入项目设置日期',exact:true}).click();
  };
  try {
    await schedule(p.id,'2026-12-15');
    await page.getByRole('button',{name:'将目标日期设为 2026-12-15',exact:true}).click();
    await expect.poll(()=>writes.length).toBe(1);
    await schedule(q.id,'2026-12-16');
    await expect(page.getByRole('button',{name:'将目标日期设为 2026-12-16',exact:true})).toBeEnabled();
    await schedule(p.id,'2026-12-17');
    const confirm = page.getByRole('button',{name:'将目标日期设为 2026-12-17',exact:true});
    await expect(confirm).toBeDisabled();
    await expect(page.locator('#project-target-date input')).toBeDisabled();
    expect(writes).toEqual(['2026-12-15']);
    release();
    await expect(confirm).toBeEnabled();
    await expect(page.locator('#project-target-date input')).toHaveValue('2026-12-15');
    await confirm.click();
    await expect(page.locator('#project-target-date input')).toHaveValue('2026-12-17');
    expect(writes).toEqual(['2026-12-15','2026-12-17']);
  } finally {release();}
});

test('mobile month fits and day selection exposes its agenda', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await setup(page,[{id:'mobile-calendar',title:'Mobile project',target_date:'2026-12-15'}]);
  await day(page,'2026-12-15').click();
  await expect(page.locator('#calendar-day-detail')).toHaveAttribute('data-date','2026-12-15');
  await expect(page.locator('[data-calendar-agenda-project="mobile-calendar"]')).toBeVisible();
  for(const width of [390,320]) {
    await page.setViewportSize({width,height:844});
    const size = await page.locator('#overview-calendar').evaluate(el=>({client:el.clientWidth,scroll:el.scrollWidth,grid:el.querySelector('table').getBoundingClientRect().width,day:el.querySelector('[data-calendar-date]').getBoundingClientRect().height}));
    expect(size.scroll).toBeLessThanOrEqual(size.client+1);
    expect(size.grid).toBeLessThanOrEqual(size.client+1);
    expect(size.day).toBeGreaterThanOrEqual(44);
  }
  await page.locator('[data-calendar-agenda-project="mobile-calendar"]').click();
  await expect(page.locator('#project-target-date input')).toHaveValue('2026-12-15');
  await page.locator('#nav-toggle').click();
  await gotoWork(page);
  await day(page,'2026-12-20').click();
  await page.getByLabel('选择要安排的项目',{exact:true}).selectOption('mobile-calendar');
  await page.getByRole('button',{name:'进入项目设置日期',exact:true}).click();
  const confirm = page.getByRole('button',{name:'将目标日期设为 2026-12-20',exact:true});
  await expect(confirm).toBeVisible();
  const bounds = await page.locator('#project-target-date').boundingBox();
  expect(bounds.x).toBeGreaterThanOrEqual(0);
  expect(bounds.x+bounds.width).toBeLessThanOrEqual(320);
  const label = await page.locator('#project-target-date label').boundingBox();
  expect(label.height).toBeLessThanOrEqual(48);
});
