import {test, expect} from '@playwright/test';
import {login, TOKEN} from './_studio.mjs';
import {project} from './_parity.mjs';

const current = 'a'.repeat(40), target = 'b'.repeat(40);
const plan = {current_commit: current, tip_commit: target, already_current: false};
const git = {source: 'git', version: '0.9.1', commit: current, ref: 'main', boot_id: 'first'};

async function openPane(page, pane) {
  if (await page.locator('#nav-toggle').isVisible()) await page.locator('#nav-toggle').click();
  const nav = page.locator('[data-view="' + pane + '"]');
  if (pane === 'hosts') await expect(nav).toContainText('版本与升级');
  await nav.click();
}

// Intercept every mutation before login. No test may touch the checkout.
async function setup(page, build, check, apply) {
  const calls = [];
  await page.route('**/api/v1/setup/upgrade*', async route => {
    const request = route.request();
    const isCheck = request.url().endsWith('/upgrade-plan');
    calls.push([isCheck ? 'check' : 'apply', request.postDataJSON()]);
    const handler = isCheck ? check : apply;
    if (handler) return handler(route);
    return route.fulfill({json: isCheck ? plan : {status: 'updated', commit: target, restarting: true}});
  });
  await project(page, s => {
    s.cloud_build = build;
    s.hosts = [{id: 'pc', name: 'Office', transport: 'connector'}];
    s.devices = [{id: 'pc', online: true, source: 'git', commit: 'c'.repeat(40)}];
    s.installations = [];
  });
  await login(page);
  await openPane(page, 'hosts');
  await expect(page.locator('#upgrade-cloud')).toBeInViewport();
  expect(calls).toEqual([]);
  return calls;
}

test.beforeEach(async ({page, isMobile}) => {
  if (isMobile && page.viewportSize().width > 640) await page.setViewportSize({width: 390, height: 844});
});

test.afterEach(async ({page}) => { await page.unrouteAll({behavior: 'wait'}); });

for (const [source, reason] of [['build', '安装包'], ['unknown', '安装来源'], [undefined, '安装来源']]) {
  test('visible but disabled for ' + source, async ({page}) => {
    const calls = await setup(page, source ? {...git, source} : undefined);
    await expect(page.locator('#upgrade-cloud')).toBeDisabled();
    await expect(page.locator('#cloud-upgrade-status')).toContainText(reason);
    await expect(page.locator('#upgrade-all-devices')).toBeEnabled({enabled: !!source});
    expect(calls).toEqual([]);
  });
}

test('check, cancel, confirm once and verify a new boot across pane changes', async ({page}) => {
  const build = {...git};
  const calls = await setup(page, build);
  const button = page.locator('#upgrade-cloud'), status = page.locator('#cloud-upgrade-status');
  await expect(button).toHaveText('检查更新');
  await button.click();
  await expect(button).toHaveText('升级云端');
  await expect(status).toContainText('bbbbbbb');
  page.once('dialog', d => d.dismiss());
  await button.click();
  expect(calls).toEqual([['check', {}]]);
  await button.click();
  await expect(button).toHaveText('升级云端');
  let prompt;
  page.once('dialog', d => { prompt = d.message(); return d.accept(); });
  await button.click();
  await expect(status).toContainText('重启');
  expect(prompt).toContain(target);
  expect(calls).toEqual([['check', {}], ['check', {}], ['apply', {target_commit: target, expected_current: current}]]);
  await openPane(page, 'chat');
  await openPane(page, 'hosts');
  await expect(page.locator('#upgrade-all-devices')).toBeDisabled();
  await expect(page.getByRole('button',{name: '升级此设备', exact: true})).toBeDisabled();
  build.commit = target;
  await page.locator('#refresh').click();
  await expect(page.locator('#cloud-version')).toContainText('bbbbbbb');
  await expect(button).toBeDisabled();
  await expect(status).toContainText('重启');
  build.boot_id = 'second';
  await page.locator('#refresh').click();
  await expect(status).toContainText('升级完成');
  await expect(button).toBeEnabled();
  expect(calls).toHaveLength(3);
});

test('check locks every upgrade, rejects bad plans and permits a fresh check', async ({page}) => {
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  let attempt = 0;
  const calls = await setup(page, git, async route => {
    if (++attempt === 1) {
      await gate;
      return route.fulfill({status: 504, json: {code: 'git_fetch_timeout'}});
    }
    if (attempt === 2) return route.fulfill({json: {...plan, tip_commit: 'short'}});
    if (attempt === 3) return route.fulfill({json: {...plan, current_commit: 'd'.repeat(40)}});
    return route.fulfill({json: {...plan, tip_commit: current, already_current: true}});
  });
  const button = page.locator('#upgrade-cloud'), status = page.locator('#cloud-upgrade-status');
  await button.click();
  try {
    await expect(status).toContainText('正在检查');
    await expect(button).toBeDisabled();
    await expect(page.locator('#upgrade-all-devices')).toBeDisabled();
    await expect(page.getByRole('button', {name: '升级此设备', exact: true})).toBeDisabled();
    await openPane(page, 'chat');
    await openPane(page, 'hosts');
    await expect(button).toBeDisabled();
  } finally { release(); }
  await expect(status).toContainText('git_fetch_timeout');
  await button.click();
  await expect(status).toContainText('invalid_response');
  await button.click();
  await expect(status).toContainText('cloud_upgrade_target_changed');
  await button.click();
  await expect(status).toContainText('已是最新版本');
  expect(calls.map(c => c[0])).toEqual(['check','check','check','check']);
});

test('a changed snapshot invalidates the plan and a stale apply requires another check', async ({page}) => {
  const build = {...git};
  const calls = await setup(page, build, undefined, r => r.fulfill({status:409, json:{code:'cloud_upgrade_target_changed'}}));
  const button = page.locator('#upgrade-cloud');
  await button.click();
  await expect(button).toHaveText('升级云端');
  build.boot_id = 'different';
  await page.locator('#refresh').click();
  await expect(button).toHaveText('检查更新');
  await button.click();
  await expect(button).toHaveText('升级云端');
  page.once('dialog', d => d.accept());
  await button.click();
  await expect(page.locator('#cloud-upgrade-status')).toContainText('cloud_upgrade_target_changed');
  await expect(button).toHaveText('检查更新');
  expect(calls.map(c => c[0])).toEqual(['check','check','apply']);
});

for (const [name, respond] of [
  ['lost response', r => r.abort()],
  ['incomplete acknowledgement', r => r.fulfill({json: {}})],
  ['wrong target', r => r.fulfill({json: {status: 'updated', restarting: true, commit: current}})],
]) {
  test(name + ' cannot claim success or resend', async ({page}) => {
    const calls = await setup(page, git, undefined, respond);
    const button = page.locator('#upgrade-cloud');
    await button.click();
    await expect(button).toHaveText('升级云端');
    page.once('dialog', d => d.accept());
    await button.click();
    await expect(page.locator('#cloud-upgrade-status')).toContainText('尚未确认');
    await page.locator('#refresh').click();
    await expect(button).toHaveText('检查更新');
    expect(calls.map(c => c[0])).toEqual(['check','apply']);
  });
}

test('long branch names fit a narrow screen and the controls follow the selected locale', async ({page}) => {
  await page.setViewportSize({width: 320, height: 568});
  const calls = await setup(page, {...git, ref: 'x'.repeat(80)});
  await page.locator('#lang-toggle').click();
  await expect(page.locator('#upgrade-title')).toHaveText('Version & updates');
  await expect(page.locator('#upgrade-cloud')).toHaveText('Check for updates');
  await expect(page.locator('#upgrade-cloud')).toBeInViewport();
  expect(await page.locator('#hosts-view').evaluate(e => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(1);
  expect(calls).toEqual([]);
});

test('restart without a changed boot times out without claiming success or replaying', async ({page}) => {
  await page.clock.install();
  const calls = await setup(page, git);
  const button = page.locator('#upgrade-cloud'), status = page.locator('#cloud-upgrade-status');
  await button.click();
  await expect(button).toHaveText('升级云端');
  page.once('dialog', d => d.accept());
  await button.click();
  await expect(status).toContainText('重启');
  await page.clock.fastForward(46000);
  await expect(status).toContainText('尚未确认');
  await expect(button).toHaveText('检查更新');
  expect(calls.map(c => c[0])).toEqual(['check','apply']);
});

for (const matches of [true, false]) {
  test('restart expires the cookie, then verifies a ' + (matches ? 'matching' : 'different') + ' target after login', async ({page}) => {
    await page.clock.install();
    const build = {...git};
    const calls = await setup(page, build);
    const button = page.locator('#upgrade-cloud'), status = page.locator('#cloud-upgrade-status');
    await button.click();
    await expect(button).toHaveText('升级云端');
    page.once('dialog', d => d.accept());
    await button.click();
    await expect(status).toContainText('重启');
    // The new process has no sessions from its predecessor. The real
    // snapshot endpoint must return 401 even if SSE never opens again.
    await page.context().clearCookies();
    build.boot_id = 'second';
    build.commit = matches ? target : 'e'.repeat(40);
    await page.clock.fastForward(6000);
    await expect(page.locator('#login-form')).toContainText('重新登录');
    await page.locator('#token').fill(TOKEN);
    await page.locator('#login-form button').click();
    await expect(status).toContainText(matches ? '升级完成' : '尚未确认');
    await expect(button).toHaveText('检查更新');
    expect(calls.map(c => c[0])).toEqual(['check','apply']);
  });
}
