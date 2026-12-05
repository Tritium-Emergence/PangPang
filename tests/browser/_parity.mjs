export const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aD1sAAAAASUVORK5CYII=', 'base64');
export async function project(page, mutate, messages) {
  let presentation;
  await page.route('**/api/v1/snapshot', async (route) => {
    const response = await route.fetch();
    if (!response.ok()) return route.fulfill({response});
    const s = await response.json(); mutate(s);
    presentation = s;
    return route.fulfill({response, json: s});
  });
  // These specs isolate rendering. Feed their explicit presentation data to the
  // new read API too; production no longer builds lists from bounded /snapshot.
  // Real projection, pagination, authority and mutation semantics are exercised by
  // calendar-unified and test_work_calendar, not by this deliberately small double.
  await page.route('**/api/v1/work-calendar?*', async route => {
    if (!presentation) return route.continue();
    const s = presentation, q = new URL(route.request().url()).searchParams;
    const names = Object.fromEntries((s.bots || []).map(b => [b.id,b.name]));
    const works = (s.work || []).map(w => ({
      key:'work:'+w.id, id:w.id, type:'work', title:w.goal, owner_bot_id:w.owner_bot_id,
      owner:names[w.owner_bot_id], status:w.status==='active' ? ({blocked:'blocked',working:'waiting',unknown:'unknown'}[w.attention] || 'ready') : w.status,
      work:w, date_basis:'created', can_continue:w.kind==='conversation',
      task_ids:(s.tasks || []).filter(t=>t.work_id===w.id).map(t=>t.id),
      artifacts:(s.artifacts || []).filter(a=>a.work_id===w.id),
      exchanges:(s.exchanges || []).filter(e=>e.source_work_id===w.id || e.work_id===w.id).map(e=>({...e,source_name:names[e.source_bot_id]||e.source_bot_id,target_name:names[e.target_bot_id]||e.target_bot_id})),
    }));
    const routines = (s.routines || []).map(r => ({key:'routine:'+r.id,id:r.id,type:'routine',title:r.title||r.instruction.slice(0,100),routine:r,status:r.approval_state==='pending'?'approval':r.active?'enabled':'paused',child_count:works.filter(w=>w.work.routine_id===r.id).length}));
    const projects = (s.projects || []).map(p=>({key:'project:'+p.id,id:p.id,type:'project',title:p.title,description:p.goal,status:p.status||'进行中'}));
    const all = [...works,...routines,...projects], mode=q.get('mode');
    let items = mode==='roots' ? all.filter(r=>!q.get('type')||q.get('type')==='all'||r.type===q.get('type'))
      : mode==='children' ? works.filter(w=>'routine:'+w.work.routine_id===q.get('key')) : [];
    const total=items.length, offset=Number(q.get('offset')||0),limit=Number(q.get('limit')||50);
    items=items.slice(offset,offset+limit);
    return route.fulfill({json:{snapshot:'presentation',as_of:100,today:'2026-12-05',timezone:'Asia/Shanghai',from:q.get('from'),to:q.get('to'),complete:true,preview_complete:true,total,offset,next_offset:offset+limit<total?offset+limit:null,items,item:mode==='detail'?all.find(r=>r.key===q.get('key')):undefined,summary:Object.fromEntries(['mine','running','exceptions','unread'].map(k=>[k,{work_count:0,plan_count:0}])),days:{}}});
  });
  await page.route('**/api/v1/tasks/*', async route => {
    if(route.request().method()!=='GET')return route.continue();
    const task=presentation?.tasks?.find(t=>route.request().url().endsWith('/'+t.id));
    return task?route.fulfill({json:task}):route.continue();
  });
  if (messages) await page.route('**/api/v1/bots/bot-main/messages', async (route) => {
    if (route.request().method() !== 'GET') return route.continue();
    const response = await route.fetch();
    return response.ok() ? route.fulfill({response, json: messages}): route.fulfill({response});
  });
}

// Mirror the server's artifact history contract (pangpang/http.py "artifacts" over
// Store.find_page(newest=True)): newest-first rows, a limit+1 probe to learn whether
// a further page exists, and next_cursor = the last returned row's id, exclusive.
// The artifact browser reads THIS endpoint; /snapshot no longer feeds its cards, so
// a spec that needs artifact cards must route it. One deliberate divergence: the
// server 404s an unknown cursor (Store.keyset raises not_found) and no spec sends
// one, so this double does not model that branch.
export async function routeArtifacts(page, items) {
  const newestFirst = [...items].reverse();
  await page.route('**/api/v1/artifacts?*', (route) => {
    const q = new URL(route.request().url()).searchParams;
    const limit = Math.min(100, Math.max(1, parseInt(q.get('limit') || '20', 10)));
    const cursor = q.get('cursor');
    const start = cursor ? newestFirst.findIndex((a) => a.id === cursor) + 1: 0;
    const probe = newestFirst.slice(start, start + limit + 1);
    const rows = probe.slice(0, limit);
    const more = probe.length > limit;
    return route.fulfill({json: {items: rows, next_cursor: more && rows.length ? rows[rows.length - 1].id: null}});
  });
}

export const WEBM = Buffer.from('GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAAIREU2bdLpNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIHYTbuMU6uEElTDZ1OsggEeTbuMU6uEHFO7a1OsggH77AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmsirXsYMPQkBNgI1MYXZmNjAuMTYuMTAwV0GNTGF2ZjYwLjE2LjEwMESJiEB/QAAAAAAAFlSua8GuAQAAAAAAADjXgQFzxYjdeChcLXQReZyBACK1nIN1bmSIgQCGhVZfVlA4g4EBI+ODhA7msoDgibCBELqBEJqBAhJUw2f8c3OgY8CAZ8iaRaOHRU5DT0RFUkSHjUxhdmY2MC4xNi4xMDBzc9ZjwItjxYjdeChcLXQReWfIoUWjh0VOQ09ERVJEh5RMYXZjNjAuMzEuMTAyIGxpYnZweGfIoUWjiERVUkFUSU9ORIeTMDA6MDA6MDAuNTAwMDAwMDAwAB9DtnXX54EAo7uBAACAsAIAnQEqEAAQAABHCIWFiIWEiAICAnWqA/gCDP37AP77aJf/PTNeYP8nP/25H+3I/25H/7bCAKOVgQD6ALEBAAEQEAAYABhYL/QACAAAHFO7a5G7j7OBALeK94EB8YIBn/CBAw==', 'base64');

export const WAV = Buffer.from('UklGRmYDAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgATElTVBoAAABJTkZPSVNGVA4AAABMYXZmNjAuMTYuMTAwAGRhdGEgAwAAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgIA=', 'base64');
