import {test, expect} from '@playwright/test';
import {login, snapshot} from './_studio.mjs';
const detail=p=>p.locator('#work-calendar-detail'), editor=p=>p.locator('#calendar-event-editor');
async function open(page) {
  await page.clock.install({time:new Date('2026-12-05T04:00:00Z')});await login(page);
  if(await page.locator('#nav-toggle').isVisible())await page.locator('#nav-toggle').click();
  await page.locator('[data-view=work]').click();
  await page.locator('[data-work-tab=calendar]').click();
  await expect(page.locator('.wc-asof')).toBeVisible();
}
async function post(page,path,body) {
  return page.evaluate(async({path,body})=>{
    const r=await fetch('/api/v1/'+path,{method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':crypto.randomUUID()},body:JSON.stringify(body)});
    if(!r.ok)throw new Error('Mutation failed '+r.status);return r.json();
  },{path,body});
}
async function refresh(page){await page.locator('.wc-asof button').click();await expect(page.getByRole('status').filter({hasText:'正在读取'})).toHaveCount(0);}
async function newEvent(page,date){await page.getByLabel('选择日期',{exact:true}).fill(date);await page.getByRole('button',{name:'＋ 新建日程',exact:true}).click();}
async function editEvent(page,title){await page.locator('#work-agenda').getByRole('button',{name:title,exact:true}).click();await detail(page).getByRole('button',{name:'编辑日程'}).click();}
test.afterEach(async({page})=>{await page.unrouteAll({behavior:'ignoreErrors'});});

test('compact week/month selects dates; keyboard crosses years without creating work',async({page})=>{
  await open(page);await expect(page.locator('[data-calendar-day]')).toHaveCount(7);
  await page.getByRole('button',{name:'月',exact:true}).click();await expect(page.locator('[data-calendar-day]')).toHaveCount(35);
  expect((await page.locator('.wc-grid').boundingBox()).height).toBeLessThan(480);
  if(await page.evaluate(()=>matchMedia('(pointer: coarse)').matches)) {
    const today=page.locator('[data-calendar-date="2026-12-05"]');
    await expect(today.locator('.wc-mobile-count')).toContainText('项');
    expect((await today.boundingBox()).height).toBeGreaterThanOrEqual(44);
    await expect(page.locator('.wc-grid.month .wc-chips').first()).toBeHidden();
  }
  const writes=[];page.on('request',r=>{if(r.method()==='POST')writes.push(r.url());});
  await page.locator('[data-calendar-date="2026-12-31"]').click();await expect(editor(page)).toHaveCount(0);
  await page.keyboard.press('ArrowRight');await expect(page.locator('[data-calendar-date="2027-01-01"]')).toBeFocused();
  await page.keyboard.press('Enter');await expect(page.locator('.wc-agenda-heading')).toContainText('2027年1月1日');expect(writes).toEqual([]);
});

test('23 slots aggregate once; one failed unread result and 22 coalesced entries remain accessible',async({page})=>{
  await open(page);const agenda=page.locator('#work-agenda');
  const group=agenda.locator('[data-calendar-row]').filter({hasText:'每日跟进'});await expect(group).toHaveCount(1);
  await group.getByRole('button',{name:'每日跟进',exact:true}).click();const runs=agenda.locator('.wc-group-runs').first();
  await expect(runs.locator('[data-calendar-row]')).toHaveCount(23);await expect(runs.locator('[data-state=coalesced]')).toHaveCount(22);
  const failed=runs.locator('[data-state=failed]').locator('..').getByRole('button');await failed.click();
  await expect(detail(page)).toContainText('失败');await expect(detail(page)).toContainText('未读');await expect(detail(page)).toContainText('需要查看执行回执');
  await page.keyboard.press('Escape');await expect(failed).toBeFocused();
});

test('attention locates a specific occurrence beyond page 1 and restores filters',async({page})=>{
  await open(page);await page.getByLabel('工作类型',{exact:true}).selectOption('project');
  await page.getByRole('button',{name:/异常待查看/}).click();await page.locator('.wc-focus').getByRole('button',{name:'密集分页最后一次结果'}).click();
  await detail(page).getByRole('button',{name:'在日历中定位'}).click();await expect(page.getByLabel('工作类型',{exact:true})).toHaveValue('all');
  const target=page.locator('[data-work-open="run:密集分页-run-74"]');await expect(target).toBeVisible();await expect(target).toBeFocused();
  await page.getByRole('button',{name:/返回定位前视图/}).click();await expect(page.getByLabel('工作类型',{exact:true})).toHaveValue('project');
});

test('attributed works paginate in the roots view; plain chat works never enter the calendar; metadata preserves authority and scheduling',async({page})=>{
  await open(page);await page.getByRole('button',{name:'按工作',exact:true}).click();
  await expect(page.locator('#work-grid')).not.toContainText('普通对话');
  await page.getByLabel('工作类型',{exact:true}).selectOption('work');
  const list=page.locator('#work-grid');await expect(list.locator('[data-calendar-row]')).toHaveCount(50);
  await list.getByRole('button',{name:'下一页',exact:true}).click();await expect(list).toContainText('51–100');
  await list.getByRole('button',{name:'下一页',exact:true}).click();await expect(list).toContainText('未排期工作 110');
  await expect(list).not.toContainText('普通对话');
  await page.getByLabel('工作类型',{exact:true}).selectOption('routine');await list.getByRole('button',{name:'每日跟进',exact:true}).click();
  const before=(await snapshot(page)).routines.find(r=>r.title==='每日跟进');
  await detail(page).getByRole('button',{name:'保存名称与归属'}).click();await expect(detail(page)).toHaveCount(0);
  const after=(await snapshot(page)).routines.find(r=>r.id===before.id);
  for(const key of ['active','next_run_at','approval_state','approved_digest','schedule_version'])expect(after[key]).toEqual(before[key]);
});

test('manual events persist, edit and delete without changing project target dates',async({page},info)=>{
  await open(page);const project=(await snapshot(page)).projects.find(p=>p.title==='发布准备'),title='Meeting '+(info.project.name||'local');
  await newEvent(page,'2026-12-05');await editor(page).getByLabel('标题',{exact:true}).fill(title);
  await editor(page).getByLabel('结束日期（含当天）',{exact:true}).fill('2026-12-07');await editor(page).getByLabel('关联项目（可选）',{exact:true}).selectOption(project.id);
  await editor(page).getByRole('button',{name:'保存',exact:true}).click();await expect(editor(page)).toHaveCount(0);
  let saved=(await snapshot(page)).calendar_events.find(e=>e.title===title);expect(saved).toMatchObject({start:'2026-12-05',end:'2026-12-07',project_id:project.id});
  await editEvent(page,title);await editor(page).getByLabel('全天',{exact:true}).uncheck();
  await editor(page).getByLabel('开始',{exact:true}).fill('2026-12-05T09:00');await editor(page).getByLabel('结束',{exact:true}).fill('2026-12-05T10:00');
  await editor(page).getByRole('button',{name:'保存',exact:true}).click();await expect(editor(page)).toHaveCount(0);
  await editEvent(page,title);await expect(editor(page).getByLabel('开始',{exact:true})).toHaveValue('2026-12-05T09:00');
  await editor(page).getByRole('button',{name:'删除事件',exact:true}).click();await editor(page).getByRole('button',{name:'确认删除',exact:true}).click();await expect(editor(page)).toHaveCount(0);
  saved=await snapshot(page);expect(saved.calendar_events.some(e=>e.title===title)).toBe(false);expect(saved.projects.find(p=>p.id===project.id).target_date).toBe('2026-12-20');
});

test('lost event response retries one create and stale event edit cannot overwrite current content',async({page},info)=>{
  await open(page);let first=true;const keys=[],title='Retry '+(info.project.name||'local');
  await page.route('**/api/v1/calendar-events',async route=>{
    if(route.request().method()!=='POST')return route.continue();keys.push(route.request().headers()['idempotency-key']);const response=await route.fetch();
    if(first){first=false;await route.abort('failed');}else await route.fulfill({response});
  });
  await newEvent(page,'2026-12-05');await editor(page).getByLabel('标题',{exact:true}).fill(title);await editor(page).getByRole('button',{name:'保存',exact:true}).click();
  await expect(editor(page).getByRole('alert')).toBeVisible();await expect(editor(page).getByLabel('标题',{exact:true})).toBeDisabled();
  await editor(page).getByRole('button',{name:'重试保存',exact:true}).click();await expect(editor(page)).toHaveCount(0);expect(keys).toHaveLength(2);expect(keys[0]).toBe(keys[1]);
  const events=(await snapshot(page)).calendar_events.filter(e=>e.title===title);expect(events).toHaveLength(1);
  await editEvent(page,title);await post(page,'calendar-events/'+events[0].id,{...events[0],title:'New '+title});
  await editor(page).getByLabel('标题',{exact:true}).fill('Stale');await editor(page).getByRole('button',{name:'保存',exact:true}).click();
  await expect(editor(page).getByRole('alert')).toContainText('事件已被修改或删除');await editor(page).getByRole('button',{name:'取消',exact:true}).click();await expect(page.locator('#work-agenda')).toContainText('New '+title);
});

test('weekly edits preserve weekdays and pause scheduling for explicit approval',async({page},info)=>{
  await open(page);const r=await post(page,'routines',{instruction:'Weekly '+(info.project.name||'local'),schedule:{type:'weekly',time:'09:00',weekdays:[1,5]}});await refresh(page);
  await page.getByRole('button',{name:'按工作',exact:true}).click();await page.getByLabel('工作类型',{exact:true}).selectOption('routine');
  await page.locator('#work-grid [data-work-open="routine:'+r.id+'"]').click();await detail(page).getByRole('button',{name:'修改执行计划'}).click();const form=page.locator('#routine-editor');
  await expect(form.getByLabel('二',{exact:true})).toBeChecked();await expect(form.getByLabel('六',{exact:true})).toBeChecked();await form.getByLabel('工作目标',{exact:true}).fill('Edited '+(info.project.name||'local'));
  await form.getByRole('button',{name:'保存并待批准'}).click();await expect(form).toHaveCount(0);
  const saved=(await snapshot(page)).routines.find(item=>item.id===r.id);expect(saved.schedule.weekdays).toEqual([1,5]);expect(saved.active).toBe(false);expect(saved.approval_state).toBe('pending');
});

test('calendar and editor fit 320, 390 and 1024 px',async({page})=>{
  await page.setViewportSize({width:390,height:844});await open(page);
  for(const width of [320,390,1024]){
    await page.setViewportSize({width,height:844});const size=await page.locator('#work-calendar').evaluate(e=>({client:e.clientWidth,scroll:e.scrollWidth}));expect(size.scroll).toBeLessThanOrEqual(size.client+1);
    await newEvent(page,'2026-12-05');await editor(page).getByLabel('全天',{exact:true}).uncheck();const bounds=await editor(page).boundingBox();expect(bounds.x).toBeGreaterThanOrEqual(0);expect(bounds.x+bounds.width).toBeLessThanOrEqual(width);
    expect(await editor(page).evaluate(e=>e.scrollWidth<=e.clientWidth+1)).toBe(true);await editor(page).getByRole('button',{name:'取消',exact:true}).click();
  }
});

test('expired child pages require explicit reread; no mixed snapshot rows',async({page})=>{
  await open(page);let expired=true;
  await page.route('**/api/v1/work-calendar?*',async route=>{
    const q=new URL(route.request().url()).searchParams;
    if(expired&&q.get('mode')==='occurrences')return route.fulfill({status:409,json:{code:'work_calendar_expired'}});
    return route.continue();
  });
  await page.locator('#work-agenda').getByRole('button',{name:'每日跟进',exact:true}).click();
  const failure=page.locator('#work-agenda [role=alert]');await expect(failure).toContainText('work_calendar_expired');
  await expect(page.locator('.wc-group-runs [data-calendar-row]')).toHaveCount(0);
  expired=false;await failure.getByRole('button',{name:'重新读取'}).click();
  await expect(failure).toHaveCount(0);
  await page.locator('#work-agenda').getByRole('button',{name:'每日跟进',exact:true}).click();
  await expect(page.locator('.wc-group-runs [data-calendar-row]')).toHaveCount(23);
});

test('closing detail fences a delayed parent response',async({page})=>{
  await open(page);await page.getByRole('button',{name:/异常待查看/}).click();
  await page.locator('.wc-focus').getByRole('button',{name:'每日跟进最后一次结果'}).click();
  let release,started=false;const held=new Promise(r=>release=r);
  await page.route('**/api/v1/work-calendar?*',async route=>{
    const q=new URL(route.request().url()).searchParams;
    if(q.get('mode')==='detail'&&q.get('key').startsWith('routine:')){started=true;await held;}
    return route.continue();
  });
  await detail(page).getByRole('button',{name:'查看所属工作'}).click();await expect.poll(()=>started).toBe(true);
  await detail(page).getByRole('button',{name:'关闭详情'}).click();
  const delivered=page.waitForResponse(r=>r.url().includes('mode=detail')&&r.url().includes('routine%3A'));
  release();await delivered;await expect(detail(page)).toHaveCount(0);
});

test('work artifacts open above detail and restore its focus on close',async({page})=>{
  await page.setViewportSize({width:1440,height:1000});await open(page);
  await page.getByRole('button',{name:/异常待查看/}).click();
  await page.locator('.wc-focus').getByRole('button',{name:'每日跟进最后一次结果'}).click();
  const chip=detail(page).locator('[data-file-chip="calendar-result"]');await chip.click();
  await expect(page.getByTestId('document-preview')).toHaveText('Actual calendar work artifact');
  await expect(page.locator('#file-inspector a[download]')).toBeVisible();
  await page.getByRole('button',{name:'关闭文件预览'}).click();
  await expect(detail(page)).toBeVisible();await expect(chip).toBeFocused();
});

test('coalesced history locates the exact occurrence on a later calendar page',async({page})=>{
  await open(page);await page.getByRole('button',{name:'按工作',exact:true}).click();
  await page.getByLabel('工作类型',{exact:true}).selectOption('routine');
  await page.locator('#work-grid').getByRole('button',{name:'密集分页',exact:true}).click();
  await detail(page).locator('.wc-page [data-work-open]').first().click();
  await detail(page).locator('[data-work-open="run:密集分页-run-60"]').click();
  await expect(detail(page)).toContainText('本次未另开工作');
  await detail(page).getByRole('button',{name:'在日历中定位'}).click();
  const located=page.locator('#work-agenda [data-work-open="run:密集分页-run-60"]');
  await expect(located).toBeVisible();await expect(located).toBeFocused();
  await page.getByRole('button',{name:/返回定位前视图/}).click();
  await expect(page.getByLabel('工作类型',{exact:true})).toHaveValue('routine');
  await expect(page.getByRole('button',{name:'按工作',exact:true})).toHaveAttribute('aria-pressed','true');
});

test('repeating locate after paging away reveals the same occurrence again',async({page})=>{
  await open(page);
  const settings=()=>page.locator('#work-agenda [data-calendar-row^="group:"]').filter({hasText:'密集分页'}).locator('..').getByRole('button',{name:'计划设置'});
  const locateAgain=async()=>{
    await settings().click();
    await detail(page).locator('.wc-page [data-work-open]').first().click();
    await detail(page).locator('[data-work-open="run:密集分页-run-60"]').click();
    await detail(page).getByRole('button',{name:'在日历中定位'}).click();
  };
  const target=page.locator('#work-agenda [data-work-open="run:密集分页-run-60"]');
  await locateAgain();await expect(target).toBeVisible();await expect(target).toBeFocused();
  await page.locator('.wc-group-runs').getByRole('button',{name:'上一页',exact:true}).click();
  await expect(target).toHaveCount(0);
  await locateAgain();await expect(target).toBeVisible();await expect(target).toBeFocused();
  await page.locator('.wc-group-runs').getByRole('button',{name:'上一页',exact:true}).click();
  await expect(target).toHaveCount(0);
});
