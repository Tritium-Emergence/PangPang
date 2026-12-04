import {test, expect} from '@playwright/test';
import {login} from './_studio.mjs';
import {project} from './_parity.mjs';
test.afterEach(async ({page}) => { await page.unrouteAll({behavior: 'wait'}); });

const target = 'a'.repeat(40);
async function seed(page, eligible = true, pending = false) {
  await project(page, (s) => {
    s.cloud_build = {source: 'git', commit: target};
    s.hosts = [{id: 'pc', name: 'Office PC', transport: 'connector'}];
    s.devices = [{id: 'pc', source: 'git', online: true, commit: eligible ? 'b'.repeat(40) : target, upgrade_pending: pending}];
    s.installations = [];
  });
  await login(page);
  await page.locator('[data-view="hosts"]').click();
}

test('one confirmation names devices and target, then shows per-device outcomes', async ({page}) => {
  let calls = 0, confirmations = 0;
  let finish;
  const gate = new Promise((resolve) => { finish = resolve; });
  await page.route('**/api/v1/devices/upgrade', async (route) => {
    calls++;
    expect(route.request().postDataJSON()).toEqual({target_commit: target});
    await gate;
    await route.fulfill({json: {target_commit: target, results: [{name: 'Office PC', status: 'blocked'}]}});
  });
  await seed(page);
  page.on('dialog', async (dialog) => {
    confirmations++;
    expect(dialog.message()).toContain('Office PC');
    expect(dialog.message()).toContain(target);
    await dialog.accept();
  });
  await page.locator('#upgrade-all-devices').click();
  await expect(page.locator('#upgrade-all-devices')).toBeDisabled();
  await expect(page.locator('#upgrade-cloud')).toBeDisabled();
  await expect(page.getByRole('button', {name: '升级此设备', exact: true})).toBeDisabled();
  finish();
  await expect(page.getByText('Office PC：任务占用，已阻断', {exact: true})).toBeVisible();
  expect(calls).toBe(1);
  expect(confirmations).toBe(1);
});

for (const [label, eligible, pending] of [['no candidates', false, false], ['pending upgrade', true, true]]) {
  test(label + ' disables batch without a request', async ({page}) => {
    let calls = 0;
    await page.route('**/api/v1/devices/upgrade', (route) => { calls++; return route.fulfill({json: {results: []}}); });
    await seed(page, eligible, pending);
    await expect(page.locator('#upgrade-all-devices')).toBeDisabled();
    expect(calls).toBe(0);
  });
}
