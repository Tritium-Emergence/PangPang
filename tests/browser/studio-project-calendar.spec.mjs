import {test, expect} from '@playwright/test';
import {login, gotoWork, snapshot} from './_studio.mjs';
import {project} from './_parity.mjs';
test.afterEach(async ({page}) => {await page.unrouteAll({behavior:'ignoreErrors'});});
const day = (page,date) => page.locator('[data-calendar-date="' + date + '"]');
const editor = page => page.locator('#calendar-event-editor');
const month = page => page.getByLabel('选择月份',{exact:true});
async function open(page) {
  await page.clock.install({time:new Date('2026-12-04T17:30:00Z')});
  await login(page);
  if(await page.locator('#nav-toggle').isVisible()) await page.locator('#nav-toggle').click();
  await gotoWork(page);
}
async function post(page,path,body) {
  return page.evaluate(async ({path,body}) => {
    const r=await fetch('/api/v1/'+path,{method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':crypto.randomUUID()},body:JSON.stringify(body)});
    if(!r.ok) throw new Error('fixture mutation failed '+r.status);
    return r.json();
  },{path,body});
}
async function backToWork(page) {
  await page.reload();
  if(await page.locator('#nav-toggle').isVisible()) await page.locator('#nav-toggle').click();
  await gotoWork(page);
}

test('compact empty month opens a visible event editor on date click, with no write on cancel',async({page})=>{
  await page.setViewportSize({width:1920,height:1080});
  await project(page,s=>{s.calendar_events=[];s.projects=[];});
  await open(page);
  const calendar=page.locator('#overview-calendar');
  await expect(calendar).toContainText('今天：2026年12月5日');
  await expect(page.locator('[data-calendar-day]')).toHaveCount(35);
  const box=await calendar.boundingBox();
  expect(box.width).toBeLessThanOrEqual(1024);
  expect(box.height).toBeLessThan(550);
  const writes=[]; page.on('request',r=>{if(r.method()==='POST'&&r.url().includes('/calendar-events'))writes.push(r);});
  await day(page,'2026-12-05').click();
  await expect(editor(page)).toBeVisible();
  await expect(editor(page).getByLabel('开始',{exact:true})).toHaveValue('2026-12-05');
  await editor(page).getByLabel('标题',{exact:true}).fill('未保存的草稿');
  await editor(page).getByRole('button',{name:'取消',exact:true}).click();
  await expect(day(page,'2026-12-05')).toBeFocused();
  expect(writes).toHaveLength(0);
  await month(page).fill('2028-02');
  await day(page,'2028-02-29').click();
  await expect(editor(page).getByLabel('开始',{exact:true})).toHaveValue('2028-02-29');
  await page.keyboard.press('Escape');
  await page.getByRole('button',{name:'今天',exact:true}).click();
  await expect(month(page)).toHaveValue('2026-12');
});

test('keyboard date navigation crosses years and Enter opens the chosen event date',async({page})=>{
  await open(page);
  await day(page,'2026-12-31').focus();
  await page.keyboard.press('ArrowRight');
  await expect(day(page,'2027-01-01')).toBeFocused();
  await expect(month(page)).toHaveValue('2027-01');
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Enter');
  await expect(editor(page).getByLabel('开始',{exact:true})).toHaveValue('2027-01-08');
  await page.keyboard.press('Escape');
  await expect(day(page,'2027-01-08')).toBeFocused();
});

test('real event API persists multi-day event, edits timed event and deletes without changing linked project',async({page},info)=>{
  await open(page);
  const linked=await post(page,'projects',{bot_id:'bot-main',title:'Event project '+info.project.name});
  await post(page,'projects/'+linked.id+'/target-date',{target_date:'2026-12-20'});
  await backToWork(page);
  const title='Calendar meeting '+info.project.name;
  await day(page,'2026-12-05').click();
  await editor(page).getByLabel('标题',{exact:true}).fill(title);
  await editor(page).getByLabel('结束日期（含当天）',{exact:true}).fill('2026-12-07');
  await editor(page).getByLabel('备注',{exact:true}).fill('Release agenda');
  await editor(page).getByLabel('关联项目（可选）',{exact:true}).selectOption(linked.id);
  await editor(page).getByRole('button',{name:'保存',exact:true}).click();
  await expect(editor(page)).toHaveCount(0);
  const event=(await snapshot(page)).calendar_events.find(e=>e.title===title);
  expect(event).toMatchObject({start:'2026-12-05',end:'2026-12-07',all_day:true,project_id:linked.id});
  await backToWork(page);
  const chip=page.locator('[data-calendar-event="'+event.id+'"]');
  await expect(chip).toHaveCount(3);
  await chip.first().click();
  await expect(editor(page).getByLabel('备注',{exact:true})).toHaveValue('Release agenda');
  await editor(page).getByLabel('全天',{exact:true}).uncheck();
  await editor(page).getByLabel('开始',{exact:true}).fill('2026-12-06T09:00');
  await editor(page).getByLabel('结束',{exact:true}).fill('2026-12-06T10:00');
  await editor(page).getByRole('button',{name:'保存',exact:true}).click();
  await expect(chip).toHaveCount(1);
  await expect(chip).toContainText('09:00');
  await chip.click();
  await editor(page).getByRole('button',{name:'删除事件',exact:true}).click();
  await editor(page).getByRole('button',{name:'确认删除',exact:true}).click();
  await expect(editor(page)).toHaveCount(0);
  await expect(chip).toHaveCount(0);
  const saved=await snapshot(page);
  expect(saved.calendar_events.some(e=>e.id===event.id)).toBe(false);
  expect(saved.projects.find(p=>p.id===linked.id).target_date).toBe('2026-12-20');
  await page.locator('[data-calendar-project="'+linked.id+'"]').click();
  await expect(page.locator('#project-target-date input')).toHaveValue('2026-12-20');
});

test('day count exposes all events and nested edit restores focus to the agenda',async({page})=>{
  const events=Array.from({length:5},(_,i)=>({id:'dense-'+i,revision:1,title:'日程 '+i,description:'',all_day:true,start:'2026-12-05',end:'2026-12-05',timezone:'Asia/Shanghai',project_id:null}));
  await project(page,s=>{s.calendar_events=events;s.projects=[];});
  await open(page);
  await expect(page.locator('[data-calendar-event]')).toHaveCount(2);
  const lastChip=await page.locator('[data-calendar-event]').last().boundingBox();
  const cell=await page.locator('[data-calendar-day="2026-12-05"]').boundingBox();
  expect(lastChip.y+lastChip.height).toBeLessThanOrEqual(cell.y+cell.height);
  const count=page.locator('[data-calendar-count="2026-12-05"]');
  await expect(count).toHaveText('5项');
  await count.click();
  await expect(page.locator('[data-calendar-agenda-event]')).toHaveCount(5);
  const third=page.locator('[data-calendar-agenda-event="dense-2"]');
  await third.click();
  await expect(editor(page).getByLabel('标题',{exact:true})).toHaveValue('日程 2');
  await page.keyboard.press('Escape');
  await expect(page.locator('#calendar-day-detail')).toBeVisible();
  await expect(third).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(count).toBeFocused();
});

test('retry after a lost create response uses the same key and creates only one real event',async({page},info)=>{
  await open(page);
  let first=true;const keys=[];
  await page.route('**/api/v1/calendar-events',async r=>{
    if(r.request().method()!=='POST')return r.continue();
    keys.push(r.request().headers()['idempotency-key']);
    const response=await r.fetch();
    if(first){first=false;await r.abort('failed');}else await r.fulfill({response});
  });
  const title='Retry event '+info.project.name;
  await day(page,'2026-12-15').click();
  await editor(page).getByLabel('标题',{exact:true}).fill(title);
  await editor(page).getByRole('button',{name:'保存',exact:true}).click();
  await expect(editor(page).getByRole('alert')).toBeVisible();
  await expect(editor(page).getByLabel('标题',{exact:true})).toBeDisabled();
  await expect(editor(page).getByLabel('备注',{exact:true})).toBeDisabled();
  await editor(page).getByRole('button',{name:'重试保存',exact:true}).click();
  await expect(editor(page)).toHaveCount(0);
  expect(keys).toHaveLength(2);expect(keys[0]).toBe(keys[1]);
  expect((await snapshot(page)).calendar_events.filter(e=>e.title===title)).toHaveLength(1);
});

test('a stale editor cannot overwrite a concurrent real event change',async({page},info)=>{
  await open(page);
  const event=await post(page,'calendar-events',{title:'Concurrent '+info.project.name,all_day:true,start:'2026-12-24',end:'2026-12-24'});
  await backToWork(page);
  const chip=page.locator('[data-calendar-event="'+event.id+'"]');
  await chip.click();
  await post(page,'calendar-events/'+event.id,{...event,title:'New server title'});
  await editor(page).getByLabel('标题',{exact:true}).fill('Stale draft');
  await editor(page).getByRole('button',{name:'保存',exact:true}).click();
  await expect(editor(page).getByRole('alert')).toContainText('事件已被修改或删除');
  expect((await snapshot(page)).calendar_events.find(e=>e.id===event.id).title).toBe('New server title');
  await editor(page).getByRole('button',{name:'取消',exact:true}).click();
  await chip.click();
  await expect(editor(page).getByLabel('标题',{exact:true})).toHaveValue('New server title');
});

test('phone calendar and event editor fit 320 and 390 px without overflow',async({page})=>{
  await page.setViewportSize({width:390,height:844});
  await project(page,s=>{s.calendar_events=[];s.projects=[];});
  await open(page);
  for(const width of [390,320]){
    await page.setViewportSize({width,height:844});
    const size=await page.locator('#overview-calendar').evaluate(el=>({client:el.clientWidth,scroll:el.scrollWidth,height:el.querySelector('table').getBoundingClientRect().height}));
    expect(size.scroll).toBeLessThanOrEqual(size.client+1);expect(size.height).toBeLessThan(350);
    await day(page,'2026-12-05').click();
    await editor(page).getByLabel('全天',{exact:true}).uncheck();
    await expect(editor(page).getByLabel('开始',{exact:true})).toHaveValue('2026-12-05T09:00');
    const bounds=await editor(page).boundingBox();expect(bounds.x).toBeGreaterThanOrEqual(0);expect(bounds.x+bounds.width).toBeLessThanOrEqual(width);
    expect(await editor(page).evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBe(true);
    await editor(page).getByRole('button',{name:'取消',exact:true}).click();
  }
});
