import {test, expect} from '@playwright/test';
import {login} from './_studio.mjs';
import {project} from './_parity.mjs';

test.afterEach(async ({page}) => { await page.unrouteAll({behavior: 'wait'}); });

async function blockedTurn(page, eligible) {
  await project(page, s => {
    s.work = [{id:'retry-work', owner_bot_id:'bot-main', status:'active', attention:'blocked', goal:'核对资料', created:100}];
    s.turns = [{id:'retry-turn', work_id:'retry-work', bot_id:'bot-main', status:'blocked', error:'model_auth_failed', revision:7, created:101}];
    s.tasks = []; s.exchanges = [];
  });
  await page.route('**/api/v1/bots/bot-main/messages', route => route.fulfill({json:[
    {id:'retry-message', bot_id:'bot-main', work_id:'retry-work', kind:'user', from:'user', content:'核对资料', created:100},
  ]}));
  const posts = [];
  await page.route('**/api/v1/turns/retry-turn/retry', route => {
    if (route.request().method() === 'GET') return route.fulfill({json:{turn_id:'retry-turn', revision:7, eligible, reason:eligible ? null:'turn_retry_unsafe'}});
    posts.push(route.request().postDataJSON());
    return route.fulfill({status:409, json:{code:'turn_retry_stale'}});
  });
  return posts;
}

test('a blocked model request explains the error on mobile and retries only after review', async ({page}) => {
  await page.setViewportSize({width:320, height:568});
  const posts = await blockedTurn(page, true);
  await login(page);
  const card = page.getByTestId('turn-failure');
  await expect(card).toContainText('API Key');
  const retry = card.getByRole('button', {name:'重试本次请求', exact:true});
  await expect(retry).toBeVisible();
  await retry.click();
  const modal = page.locator('#action-review');
  await expect(modal).toContainText('原工作、权限和预算保持不变');
  expect(posts).toEqual([]);
  await modal.getByRole('button', {name:'取消', exact:true}).click();
  expect(posts).toEqual([]);
  await retry.click();
  await modal.getByRole('button', {name:'核对信息', exact:true}).click();
  expect(posts).toEqual([]);
  await modal.getByRole('button', {name:'确认提交', exact:true}).click();
  await expect(modal.getByRole('alert')).toContainText('当前请求已变化');
  expect(posts).toEqual([{confirmed:true, revision:7}]);
  await expect(card).toContainText('API Key');
});

test('an unsafe blocked request never offers a retry or mutates on read', async ({page}) => {
  const posts = await blockedTurn(page, false);
  await login(page);
  const card = page.getByTestId('turn-failure');
  await expect(card).toContainText('本次请求暂不能安全重试');
  await expect(card.getByRole('button')).toHaveCount(0);
  expect(posts).toEqual([]);
});

test('a blocked room member is named without exposing a retry or an old failure', async ({page}) => {
  await page.setViewportSize({width:320, height:568});
  let resolved = false;
  const writes = [];
  await project(page, s => {
    s.bots.push({id:'retry-member', name:'资料伙伴', lifecycle:'active'});
    s.projects = [{id:'retry-room', title:'受阻会议', owner_bot_id:'bot-main',
      member_bot_ids:['bot-main','retry-member'], room_work_id:'retry-work', status:'进行中'}];
    s.work = [{id:'retry-work', owner_bot_id:'bot-main', room:true, project_id:'retry-room',
      status:'active', attention:'blocked', goal:'核对资料', created:100}];
    s.turns = [
      {id:'lead-turn', work_id:'retry-work', bot_id:'bot-main', status:'done', created:100},
      {id:'retry-turn', work_id:'retry-work', bot_id:'retry-member', status:'blocked', error:'model_auth_failed', revision:7, created:101},
      {id:'other-room-turn', work_id:'other-room', bot_id:'bot-main', status:'blocked', error:'model_timeout', created:102},
      ...(resolved ? [{id:'newer-turn', work_id:'retry-work', bot_id:'bot-main', status:'done', created:103}] : []),
    ];
    s.tasks = []; s.exchanges = [];
  });
  await page.route('**/api/v1/projects/retry-room/messages', route => route.fulfill({json:[]}));
  await page.route('**/api/v1/projects/retry-room/stream?*', route => route.fulfill({body:'',contentType:'text/event-stream'}));
  await page.route('**/api/v1/turns/retry-turn/retry', route => {
    if (route.request().method() !== 'GET') writes.push(route.request().method());
    return route.fulfill({json:{turn_id:'retry-turn',revision:7,eligible:false,reason:'turn_retry_room_unsupported'}});
  });
  await login(page);
  await page.locator('#nav-toggle').click();
  await page.locator('#projects-grid button').filter({hasText:'受阻会议'}).click();
  const card = page.getByTestId('turn-failure');
  await expect(card).toContainText('资料伙伴 的本次请求受阻');
  await expect(card).toContainText('API Key');
  await expect(card).toContainText('会议室暂不支持原地重试');
  await expect(card).not.toContainText('已有执行记录');
  await expect(card.getByRole('button')).toHaveCount(0);
  resolved = true;
  await page.getByRole('button', {name:'刷新', exact:true}).click();
  await expect(card).toHaveCount(0, {timeout:20000});
  expect(writes).toEqual([]);
});

test('a pending read and a ready empty chat never say the executor is missing', async ({page}) => {
  await project(page, s => {
    s.setup.capabilities = [{capability: 'executor', state: 'ready'}];
    s.tasks = []; s.turns = []; s.exchanges = []; s.work = [];
  });
  let release;
  const held = new Promise(resolve => { release = resolve; });
  await page.route('**/api/v1/bots/bot-main/messages', async route => {
    await held;
    return route.fulfill({json: []});
  });
  try {
    await login(page);
    await expect(page.locator('#messages [role=status]').filter({hasText: '正在读取'})).toBeVisible();
    await expect(page.getByTestId('chat-empty')).toHaveCount(0);
  } finally { release(); }
  await expect(page.getByTestId('chat-empty')).toContainText('开始一段对话');
});

test('offline and revoked devices cannot browse and a rejected level stays at the server value', async ({page}) => {
  await project(page, s => {
    for (const id of ['online', 'offline', 'revoked']) {
      s.hosts.push({id, name: 'test-' + id, transport: 'connector', execution_level: 'L1'});
      s.devices.push({id, online: id !== 'offline', revoked: id === 'revoked'});
    }
  });
  await page.route('**/api/v1/hosts/online/execution-level', route =>
    route.fulfill({status: 409, json: {code: 'connector_offline', advice: 'private diagnostic'}}));
  await login(page);
  await page.locator('#attach').click();
  for (const id of ['offline', 'revoked']) {
    await expect(page.locator('#file-host option[value=' + id + ']')).toHaveJSProperty('disabled', true);
  }
  await expect(page.locator('#file-host option[value=online]')).toHaveJSProperty('disabled', false);
  await page.locator('#file-close').click();
  await page.locator('[data-view=hosts]').click();
  const level = page.locator('.device-section').filter({hasText: 'test-online'}).locator('.device-head select');
  await expect(level).toHaveValue('L1');
  await level.selectOption('L2');
  await expect(page.locator('#notice')).toContainText('这台电脑当前离线');
  await expect(page.locator('#notice')).not.toContainText('private diagnostic');
  await expect(level).toHaveValue('L1');
  await expect(level).toBeEnabled();
});

test('project rollback is independent and Escape closes only the top surface', async ({page}) => {
  await project(page, s => {
    s.projects = [{id: 'demo', title: '测试项目', owner_bot_id: 'bot-main', status: '进行中', dreamed_at: 1}];
  });
  let requests = 0;
  await page.route('**/api/v1/projects/demo/rollback-memory', route => {
    requests++;
    return route.fulfill({json: {ok:true}});
  });
  await login(page);
  const rollback = page.locator('[data-dream-rollback=demo]');
  await expect(rollback.locator('xpath=ancestor::button')).toHaveCount(0);
  await rollback.press('Enter');
  await expect.poll(() => requests).toBe(1);
  await expect(page.locator('#bot-list [aria-current=true]')).toBeVisible();
  await expect(page.locator('#projects-grid [aria-current=true]')).toHaveCount(0);
  await page.setViewportSize({width: 390, height: 844});
  const rail = page.locator('aside').filter({has: page.locator('#bot-list')});
  await expect(rail).toHaveJSProperty('inert', true);
  const opener = page.locator('#nav-toggle');
  await opener.click();
  await expect(rail).toHaveJSProperty('inert', false);
  await page.locator('#new-project').click();
  await page.keyboard.press('Escape');
  await expect(page.locator('#project-dialog')).toHaveCount(0);
  await expect(opener).toHaveAttribute('aria-expanded','true');
  await page.keyboard.press('Escape');
  await expect(rail).toHaveJSProperty('inert', true);
  await expect(opener).toBeFocused();
  expect(requests).toBe(1);
});

test('technical identifiers, adjacent lists and fenced text survive rendering and copy', async ({page}) => {
  const code = 'x = max_completion_tokens';
  const text = ['参数 max_completion_tokens a_b c_d _斜体_ `a_b` [链接](https://example.org)',
    '3. third', '4. fourth', '- bullet', '```py', code, '```'].join('\n');
  await project(page, () => {}, [
    {id: 'u1', created: 1, bot_id: 'bot-main', from:'user', kind:'user', content:'原文 **加粗**'},
    {id: 'a1', created: 2, bot_id: 'bot-main', from:'bot-main', kind:'assistant', content:text},
  ]);
  await login(page);
  const message = page.getByTestId('assistant-msg');
  await expect(message.locator('em')).toHaveText(['斜体']);
  await expect(message.locator('p')).toContainText('max_completion_tokens a_b c_d');
  await expect(message.locator('ol')).toHaveAttribute('start', '3');
  await expect(message.locator('ol li')).toHaveCount(2);
  await expect(message.locator('ul li')).toHaveText('bullet');
  await expect(message.locator('p code')).toHaveText('a_b');
  await expect(message.locator('a')).toHaveAttribute('href','https://example.org');
  await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', {configurable: true,
    value: {writeText: async value => { window.copied = value; }}}));
  for (const [kind, value] of [['code', code], ['user', '原文 **加粗**'], ['msg', text]]) {
    await page.getByTestId(kind + '-copy').click();
    await expect.poll(() => page.evaluate(() => window.copied)).toBe(value);
  }
  await page.evaluate(() => { navigator.clipboard.writeText = async () => {throw Error('denied');}; });
  await page.getByTestId('code-copy').click();
  await expect(message.getByRole('status')).toContainText('复制失败');
});

test('60 stream revisions preserve scroll and the durable marker, stale streams cannot cross A-B-A', async ({page}) => {
  await page.addInitScript(() => {
    sessionStorage.setItem('conversationStreamId:bot-main', 'test-session');
    const setItem = Storage.prototype.setItem;
    window.markers = [];
    Storage.prototype.setItem = function(key, value) {
      if (key === 'lastSeenEventId:bot-main:test-session') window.markers.push(value);
      return setItem.call(this, key, value);
    };
    window.feeds = [];
    window.EventSource = class {
      constructor(url) { if (url.includes('/bots/bot-main/stream')) window.feeds.push(this); }
      close() {}
    };
  });
  await project(page, s => { s.turns = []; s.tasks = []; s.work = []; }, Array.from({length: 200}, (_, i) => ({
    id: 'm' + i, kind: 'assistant', from: 'bot-main', content: '历史 ' + i, created: i + 1,
  })));
  await login(page);
  await expect.poll(() => page.evaluate(() => window.markers)).toEqual(['m199']);
  await page.locator('#messages').evaluate(el => {
    el.scrollTop = 10;
    el.dispatchEvent(new Event('scroll'));
  });
  await page.evaluate(async () => {
    for (let rev = 1; rev <= 60; rev++) {
      window.feeds[0].onmessage({data: JSON.stringify({turn_id:'live', rev, text:'frame ' + rev})});
      await new Promise(requestAnimationFrame);
    }
  });
  await expect(page.getByTestId('stream-preview')).toContainText('frame 60');
  expect(await page.evaluate(() => window.markers)).toEqual(['m199']);
  expect(await page.locator('#messages').evaluate(el => el.scrollTop)).toBeLessThan(100);
  await page.locator('#bot-list .bot-item').filter({hasText:'文字编辑'}).click();
  await expect(page.locator('#bot-name')).toHaveText('文字编辑');
  await page.locator('#bot-list .bot-item').filter({hasText:'胖胖'}).first().click();
  await expect.poll(() => page.evaluate(() => window.feeds.length)).toBe(2);
  await page.evaluate(() => {
    window.feeds[0].onmessage({data: JSON.stringify({turn_id:'old', rev:61, text:'过期预览'})});
    window.feeds[1].onmessage({data: JSON.stringify({turn_id:'new', rev:1, text:'当前预览'})});
  });
  await expect(page.getByTestId('stream-preview')).toHaveCount(1);
  await expect(page.getByTestId('stream-preview')).toContainText('当前预览');
});

test('stream coalesces 60 ordered revisions without rerendering 200 history rows', async ({page}) => {
  await page.addInitScript(() => {
    window.stats = {commits: 0, rows: 0, parses: 0};
    window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
      supportsFiber: true, inject() { return 1; }, onCommitFiberUnmount() {},
      onCommitFiberRoot() { window.stats.commits++; },
    };
    // Count history bubble timestamps and Markdown line splits in the shipped bundle.
    const iso = Date.prototype.toISOString;
    Date.prototype.toISOString = function() {
      if (+this >= 1000 && +this <= 200000) window.stats.rows++;
      return iso.call(this);
    };
    const split = String.prototype.split;
    String.prototype.split = function(...args) {
      if (args[0] === '\n' && this.startsWith('history-probe-')) window.stats.parses++;
      return split.apply(this, args);
    };
    window.EventSource = class {
      constructor(url) { if (url.includes('/bots/bot-main/stream')) window.feed = this; }
      close() {}
    };
  });
  await project(page, s => { s.turns = []; s.tasks = []; s.work = []; }, Array.from({length: 200}, (_, i) => ({
    id: 'm' + i, kind: 'assistant', from: 'bot-main', content: 'history-probe-' + i, created: i + 1,
  })));
  await login(page);
  await expect(page.getByTestId('assistant-msg')).toHaveCount(200);
  const initial = await page.evaluate(() => window.stats);
  expect(initial.rows).toBeGreaterThanOrEqual(200);
  expect(initial.parses).toBeGreaterThanOrEqual(200);
  expect(initial.commits).toBeGreaterThan(0);
  const stats = await page.evaluate(async () => {
    const paint = () => new Promise(requestAnimationFrame);
    const send = frame => window.feed.onmessage({data: JSON.stringify({turn_id:'live', ...frame})});
    await paint();
    window.stats = {commits: 0, rows: 0, parses: 0};
    for (let rev = 1; rev <= 60; rev++) {
      send(rev === 1 ? {rev, text:'a'} : {rev, base_rev:rev - 1, delta:'a'});
      await Promise.resolve();
      if (rev % 6 === 0) await paint();
    }
    await paint();
    return window.stats;
  });
  console.log('stream metrics', stats);
  const preview = page.locator('[data-testid=stream-preview] .body');
  await expect(preview).toHaveText('a'.repeat(60));
  expect(stats.rows).toBe(0);
  expect(stats.parses).toBe(0);
  expect(stats.commits).toBeGreaterThan(0);
  expect(stats.commits).toBeLessThanOrEqual(10);
  await page.evaluate(() => {
    const send = frame => window.feed.onmessage({data: JSON.stringify({turn_id:'live', ...frame})});
    send({rev:62, base_rev:61, delta:'gap'});
    send({rev:63, text:'reset'});
    send({rev:64, base_rev:63, delta:' after tool'});
  });
  await expect(preview).toHaveText('reset after tool');
  // A completed stream without a durable final must not become a message.
  await page.evaluate(() => window.feed.onmessage({data: JSON.stringify({turn_id:'live', done:true})}));
  await expect(preview).toHaveCount(0);
  await expect(page.getByTestId('assistant-msg')).toHaveCount(200);
});

for (const room of [false, true]) test('older history retains anchor and new messages in ' + (room ? 'rooms' : 'private chat'), async ({page}) => {
  await page.setViewportSize({width:1100, height:750});
  await project(page, s => {
    s.work = []; s.turns = []; s.tasks = [];
    s.projects = [{id:'r', title:'测试项目', owner_bot_id:'bot-main', room_work_id:'rw'}];
  });
  const row = i => ({id:'m' + i, created:i + 1, kind:'assistant', from:'bot-main', content:'历史消息 ' + i});
  const latest = Array.from({length:200}, (_,i) => row(i + 201));
  const path = '**/api/v1/' + (room ? 'projects/r' : 'bots/bot-main') + '/messages';
  await page.route(path, r => r.fulfill({json:latest}));
  await page.route(path + '?before=m201', r => r.fulfill({json:Array.from({length:200}, (_,i) => row(i + 1))}));
  await page.route(path + '?before=m1', r => r.fulfill({status:400, json:{code:'invalid_message_cursor'}}));
  await login(page);
  if (room) await page.locator('#projects-grid button').filter({hasText:'测试项目'}).click();
  const older = page.getByTestId('older-messages');
  await expect(older).toBeVisible();
  await page.locator('#messages').evaluate(el => {
    el.scrollTop = 0;
    el.dispatchEvent(new Event('scroll'));
  });
  const first = page.locator('[data-timeline="message-m201"]');
  const top = await first.evaluate(el => el.getBoundingClientRect().top);
  await older.click();
  await expect(page.getByTestId('assistant-msg')).toHaveCount(400);
  await expect.poll(() => first.evaluate(el => el.getBoundingClientRect().top).then(y => Math.abs(y - top))).toBeLessThan(2);
  latest.shift(); latest.push(row(401));
  await page.locator('#refresh').click();
  await expect(page.locator('[data-timeline="message-m401"]')).toHaveCount(1);
  await expect(page.getByTestId('assistant-msg')).toHaveCount(401);
  await expect(first).toHaveCount(1);
  // More than a full live page arrived during a disconnect.
  latest.splice(0, 200, ...Array.from({length:200}, (_,i) => row(i + 405)));
  await page.route(path + '?before=m405', r => r.fulfill({json:Array.from({length:200}, (_,i) => row(i + 205))}));
  await page.locator('#refresh').click();
  await expect(older).toHaveText('补读两页之间的消息');
  await older.click();
  await expect(page.getByTestId('assistant-msg')).toHaveCount(604);
  await expect(page.locator('[data-timeline="message-m402"]')).toHaveCount(1);
  await older.click();
  await expect(page.locator('#messages')).toContainText('历史位置已失效');
  latest.shift(); latest.push(row(605));
  await page.locator('#refresh').click();
  await expect(page.locator('[data-timeline="message-m605"]')).toHaveCount(1);
  await expect(page.locator('#messages')).toContainText('历史位置已失效');
  await older.click();
  await expect(page.getByTestId('assistant-msg')).toHaveCount(200);
});

test('a late older history page cannot cross an A-B-A switch', async ({page}) => {
  const make = i => ({id:'p'+i, kind:'assistant', from:'bot-main', content:'私聊 ' + i, created:i + 1});
  await project(page, s => {s.tasks = []; s.turns = []; s.work = [];}, Array.from({length:200}, (_,i) => make(i+1)));
  let release;
  const hold = new Promise(resolve => {release = resolve;});
  await page.route('**/api/v1/bots/bot-main/messages?before=p1', async r => {await hold; await r.fulfill({json:[make(0)]});});
  await login(page);
  const pending = page.waitForRequest(r => r.url().includes('before=p1'));
  await page.getByTestId('older-messages').click();
  await pending;
  await page.locator('#bot-list .bot-item').filter({hasText:'文字编辑'}).click();
  await page.locator('#bot-list .bot-item').filter({hasText:'胖胖'}).first().click();
  await expect(page.getByTestId('assistant-msg')).toHaveCount(200);
  const done = page.waitForResponse(r => r.url().includes('before=p1'));
  release(); await done;
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  await expect(page.locator('[data-timeline="message-p0"]')).toHaveCount(0);
  await expect(page.getByTestId('older-messages')).toBeEnabled();
});
