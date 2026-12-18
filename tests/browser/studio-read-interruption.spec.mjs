import {test, expect} from '@playwright/test';
import {login, selectBot, BOT} from './_studio.mjs';

// A refresh triggered by the last action can still own a route.fetch response.
test.afterEach(async ({page}) => { await page.unrouteAll({behavior: 'wait'}); });

for (const resource of ['snapshot', 'bots/bot-main/messages']) {
  test('a partial ' + resource + ' after send keeps the shell and command intact', async ({page}) => {
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await login(page);
    await expect(page.locator('#messages .bubble').first()).toBeVisible();
    let sends = 0, committed = false, broken = 0;
    const text = '测试读取中断 ' + resource + ' ' + Date.now();
    await page.route('**/api/v1/**', async route => {
      const req = route.request();
      const path = new URL(req.url()).pathname;
      if (path === '/api/v1/bots/bot-main/messages' && req.method() === 'POST') {
        sends++;
        const response = await route.fetch();
        committed = response.ok();
        return route.fulfill({response});
      }
      if (committed && req.method() === 'GET' && path === '/api/v1/' + resource && broken === 0) {
        broken++;
        return route.fulfill({status: 200, contentType:'application/json', body: resource === 'snapshot' ? '{"bots":[' : '[{"id":'});
      }
      return route.continue();
    });
    await page.locator('#message').fill(text);
    await page.locator('#send').click();
    await expect.poll(() => broken).toBe(1);
    await expect(page.locator('#send')).toBeEnabled();
    await expect(page.locator('#messages .bubble.user').filter({hasText:text})).toHaveCount(1);
    await expect(page.getByTestId('pending-msg')).toHaveCount(0);
    await expect(page.locator('#shell')).toBeVisible();
    expect(sends).toBe(1);
    expect(errors).toEqual([]);
  });
}

const messages = '**/api/v1/bots/bot-main/messages';
const snapshot = '**/api/v1/snapshot';

// Keep reads under test control. The real SSE handoff is covered above.
async function quietLogin(page) {
  await page.addInitScript(() => { window.EventSource = class {close() {}}; });
  await login(page);
  await expect(page.locator('#messages .bubble').first()).toBeVisible();
}

for (const [name, target, bad] of [
  ['empty body', snapshot, ''], ['HTML instead of JSON', snapshot, '<html>internal-detail</html>'],
  ['incomplete snapshot', snapshot, '{"bots":[]}'], ['wrong message collection', messages, '{}'],
  ['null message row', messages, '[null]'], ['invalid timestamp', messages, '[{"id":"a","kind":"user","created":9e15}]'],
]) {
  test(name + ' preserves trusted data and draft until a successful read', async ({page}) => {
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await quietLogin(page);
    const first = page.locator('#messages .bubble').first();
    const previous = await first.innerText();
    await page.locator('#message').fill('保留我的输入');
    await page.route(target, r => r.fulfill({status:200, contentType:'application/json', body:bad}));
    await page.locator('#refresh').click();
    const alert = page.getByTestId('read-error');
    await expect(alert).toBeVisible();
    await expect(alert).not.toContainText('internal-detail');
    await expect(first).toHaveText(previous, {useInnerText: true});
    await expect(page.locator('#message')).toHaveValue('保留我的输入');
    await page.unroute(target);
    await alert.getByRole('button').click();
    await expect(alert).toHaveCount(0);
    await expect(page.locator('#message')).toHaveValue('保留我的输入');
    expect(errors).toEqual([]);
  });
}

test('first read can recover manually, even without an events reset', async ({page}) => {
  await quietLogin(page);
  await page.route(snapshot, r => r.fulfill({status:200, body:'{'}));
  await page.reload();
  const alert = page.getByTestId('read-error');
  await expect(alert).toBeVisible();
  await expect(page.locator('#shell')).toHaveCount(0);
  await page.unroute(snapshot);
  await alert.getByRole('button').click();
  await expect(page.locator('#send')).toBeVisible();
  await expect(alert).toHaveCount(0);
});

for (const target of [messages, snapshot]) {
  test('a broken 401 body still requires login on ' + target, async ({page}) => {
    await quietLogin(page);
    await page.route(target, r => r.fulfill({status:401, body:'{"code":'}));
    await page.locator('#refresh').click();
    await expect(page.locator('#token')).toBeVisible();
    await expect(page.locator('#shell')).toHaveCount(0);
    await expect(page.locator('#messages')).toHaveCount(0);
  });
}

test('unreadable and empty receipts keep the same key, explicit retry commits only once', async ({page}) => {
  await quietLogin(page);
  const keys = [], ids = [];
  const text = '回执核验 ' + Date.now();
  await page.route(messages, async r => {
    if (r.request().method() !== 'POST') return r.continue();
    keys.push(r.request().headers()['idempotency-key']);
    const response = await r.fetch();
    ids.push((await response.json()).message_id);
    if (keys.length < 3) return r.fulfill({status:200, body:keys.length === 1 ? '{"message_id":' : '{}'});
    return r.fulfill({response});
  });
  await page.locator('#message').fill(text);
  for (let n = 1; n <= 2; n++) {
    await page.locator('#send').click();
    await expect(page.locator('#notice')).toContainText('未收到完整的发送回执');
    await expect(page.locator('#message')).toHaveValue(text);
    await expect(page.locator('#messages .bubble.user').filter({hasText:text})).toHaveCount(1);
    await expect(page.getByTestId('pending-msg')).toHaveCount(0);
    expect(keys).toHaveLength(n);
    await page.locator('#notice button').click();
  }
  await page.locator('#send').click();
  await expect(page.locator('#send')).toBeEnabled();
  await expect(page.locator('#message')).toHaveValue('');
  expect(keys[0]).toBeTruthy();
  expect(ids[0]).toBeTruthy();
  expect(keys).toEqual([keys[0],keys[0],keys[0]]);
  expect(ids).toEqual([ids[0],ids[0],ids[0]]);
  expect(await page.evaluate(() => sessionStorage.getItem('pending-send:bot-main'))).toBeNull();
  await expect(page.getByTestId('pending-msg')).toHaveCount(0);
  await expect(page.locator('#messages .bubble.user').filter({hasText:text})).toHaveCount(1);
});

test('a late failed read after A to B to A cannot poison the new conversation', async ({page}) => {
  await quietLogin(page);
  let release, started;
  const wait = new Promise(r => {release = r;});
  const held = new Promise(r => {started = r;});
  await page.route(messages, async route => {
    started(); await wait;
    await route.fulfill({status:200,body:'{'});
  }, {times:1});
  await page.locator('#refresh').click();
  await held;
  await selectBot(page, BOT.aux);
  await selectBot(page, BOT.main);
  await expect(page.locator('#messages .bubble').first()).toBeVisible();
  const stale = page.waitForResponse(messages);
  release();
  await (await stale).finished();
  await page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  await expect(page.getByTestId('read-error')).toHaveCount(0);
  await expect(page.locator('#messages .bubble').first()).toBeVisible();
});

test('a transcript render fault is isolated, retry keeps the composer and never posts', async ({page}) => {
  await quietLogin(page);
  let posts = 0;
  page.on('request', r => {if (r.method() === 'POST') posts++;});
  await page.locator('#message').fill('还没发送');
  await page.evaluate(() => {
    const original = Date.prototype.toISOString;
    window.restoreClock = () => {Date.prototype.toISOString = original;};
    Date.prototype.toISOString = () => {throw Error('private-render-detail');};
  });
  await page.locator('#refresh').click();
  const fallback = page.getByTestId('pane-error');
  await expect(fallback).toBeVisible();
  await expect(fallback).not.toContainText('private-render-detail');
  await expect(page.locator('#message')).toHaveValue('还没发送');
  await expect(page.locator('#bot-list')).toBeVisible();
  await page.evaluate(() => window.restoreClock());
  await fallback.getByRole('button').click();
  await expect(page.locator('#messages .bubble').first()).toBeVisible();
  await expect(page.locator('#message')).toHaveValue('还没发送');
  expect(posts).toBe(0);
});

test('a root render fault offers explicit reload without leaking details or replaying a send', async ({page}) => {
  await quietLogin(page);
  let posts = 0;
  page.on('request', r => {if (r.method() === 'POST') posts++;});
  await page.evaluate(() => {
    const parse = Response.prototype.json;
    Response.prototype.json = async function () {
      const data = await parse.call(this);
      if (this.url.endsWith('/snapshot')) data.bots.find = () => {throw Error('private-shell-detail');};
      return data;
    };
  });
  await page.locator('#refresh').click();
  const fallback = page.getByTestId('shell-error');
  await expect(fallback).toBeVisible();
  await expect(fallback).not.toContainText('private-shell-detail');
  await fallback.getByRole('button').click();
  await expect(page.locator('#messages .bubble').first()).toBeVisible();
  expect(posts).toBe(0);
});

test('a tab write failure after acceptance never restores the sent draft', async ({page}) => {
  await quietLogin(page);
  await page.evaluate(() => {
    const write = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (key.startsWith('currentWorkId:')) throw Error('private-storage-detail');
      return write.call(this, key, value);
    };
  });
  const text = '本地状态保存失败 ' + Date.now();
  await page.locator('#message').fill(text);
  await page.locator('#send').click();
  await expect(page.locator('#send')).toBeEnabled();
  await expect(page.locator('#message')).toHaveValue('');
  await expect(page.getByTestId('pending-msg')).toHaveCount(0);
  await expect(page.locator('#messages .bubble.user').filter({hasText:text})).toHaveCount(1);
  await expect(page.locator('#notice')).not.toContainText('private-storage-detail');
});

test('room recovery only reads the project and retires its pending message', async ({page}) => {
  await quietLogin(page);
  const title = '会议室断流 ' + Date.now();
  await page.locator('#new-project').click();
  const dialog = page.locator('#project-dialog');
  await dialog.locator('input[required]').first().fill(title);
  await dialog.getByRole('button', {name:'创建项目',exact:true}).click();
  const room = '**/api/v1/projects/*/messages';
  const posts = [];
  page.on('request', req => {
    if (req.method() === 'POST' && req.url().endsWith('/messages')) posts.push(req.url());
  });
  const initial = page.waitForResponse(room);
  await page.locator('#projects-grid [role=button]').filter({hasText:title}).click();
  const url = (await initial).url();
  await expect(page.locator('#bot-name')).toHaveText(title);
  await page.route(room, r => r.request().method() === 'GET'
    ? r.fulfill({status:200, body:'[{"id":'}) : r.continue());
  await page.locator('#message').fill(title);
  await page.locator('#send').click();
  const warning = page.getByTestId('read-error');
  await expect(warning).toBeVisible();
  await expect(page.getByTestId('pending-msg')).toHaveCount(1);
  await page.unroute(room);
  await warning.getByRole('button').click();
  await expect(warning).toHaveCount(0);
  await expect(page.getByTestId('pending-msg')).toHaveCount(0);
  await expect(page.locator('#messages .bubble.user').filter({hasText:title})).toHaveCount(1);
  expect(posts).toEqual([url]);
  const stored = await (await page.request.get(url)).json();
  expect(stored.filter(m => m.content === title)).toHaveLength(1);
});

test('one transient first read recovers without SSE and never repeats a mutation', async ({page}) => {
  await quietLogin(page);
  let reads = 0, writes = 0;
  page.on('request', req => { if (req.method() === 'POST') writes++; });
  await page.route(snapshot, route => ++reads === 1
    ? route.fulfill({status:503, json:{code:'retry'}})
    : route.continue());
  await page.reload();
  await expect(page.getByTestId('read-error')).toBeVisible();
  await expect(page.locator('#shell')).toBeVisible();
  expect(reads).toBe(2);
  expect(writes).toBe(0);
});

test('a persistent startup failure retries only once and leaves manual recovery usable', async ({page}) => {
  await quietLogin(page);
  let reads = 0;
  await page.route(snapshot, route => { reads++; return route.fulfill({status:503, json:{code:'retry'}}); });
  await page.reload();
  await expect.poll(() => reads).toBe(2);
  await page.waitForTimeout(1500);
  expect(reads).toBe(2);
  await page.unroute(snapshot);
  await page.getByTestId('read-error').getByRole('button').click();
  await expect(page.locator('#shell')).toBeVisible();
});
