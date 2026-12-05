import {test, expect} from '@playwright/test';
import {login, gotoWork, openWorkDetail, openCalendarDetail} from './_studio.mjs';
import {project, routeArtifacts, PNG} from './_parity.mjs';
test.afterEach(async ({page}) => { await page.unrouteAll({behavior: 'wait'}); });

const file = {id: 'inspector-file', name: 'sample.png', path: '/workspace/sample.png', size: PNG.length, host_id: 'local'};
const textFile = {id: 'inspector-text', name: 'notes.txt', path: '/workspace/notes.txt', size: 80, host_id: 'local'};
const doc = '<script>window.previewExecuted=true</script>\nDocument content';
const long = 'Long detail '.repeat(80) + 'DETAIL END';

async function seed(page, proposal = () => ({})) {
  await project(page, (s) => {
    s.artifacts = [file, textFile];
    s.hosts = [{id: 'local', name: 'My laptop', transport: 'local'}];
    s.installations = [{id: 'executor-local', adapter: 'codex', host_id: 'local'}];
    s.probes = [{id: 'executor-local', available: true, version: 'CLI 2.1.310 https://private.test --flag-secret'}];
    s.setup.capabilities = [];
    s.work = [{id: 'compact-work', owner_bot_id: 'bot-main', kind: 'conversation', status: 'active', attention: 'settled', goal: 'Compact work', checkpoint: {summary: long}}];
    s.routines = [{id: 'compact-routine', owner_bot_id: 'bot-main', instruction: long, active: true, approval_state: 'approved', schedule: {type: 'one-shot'}, owner_policy: {name: 'Routine A'}}];
    s.bot_proposals = [{id: 'compact-proposal', action: 'update', bot_id: 'bot-main', target_name: 'Main', name: 'Main new', role: 'Helper', instructions: long, approval_digest: 'digest-a', approval_state: 'pending'}];
    Object.assign(s.bot_proposals[0], proposal());
  }, [{id: 'file-msg', bot_id: 'bot-main', kind: 'assistant', from: 'bot-main', work_id: 'compact-work', content: 'Files ready', artifact_refs: [file.id, textFile.id]}]);
  await routeArtifacts(page, [file, textFile]);
  for (const f of [file, textFile]) {
    await page.route('**/api/v1/artifacts/' + f.id, (route) => route.fulfill({json: f}));
    await page.route('**/api/v1/artifacts/' + f.id + '?download=1', (route) => route.fulfill({body: f.id === file.id ? PNG : doc, contentType: f.id === file.id ? 'image/png' : 'application/octet-stream'}));
  }
  await login(page);
}

test('chat chips open the existing inspector with metadata, download and reference actions', async ({page}) => {
  await page.setViewportSize({width: 1440, height: 1000});
  await seed(page);
  const chip = page.locator('.msg-media [data-file-chip="inspector-file"]');
  await expect(chip).toBeVisible();
  await expect(page.locator('.bubble .media-preview, .bubble img')).toHaveCount(0);
  await chip.click();
  const preview = page.locator('#file-inspector');
  await expect(preview).toBeVisible();
  await expect(preview).toContainText('sample.png');
  await expect(preview).toContainText('My laptop');
  await expect(preview).toContainText(PNG.length + ' B');
  await expect(preview.locator('img')).toBeVisible();
  await expect(preview.locator('a[download]')).toHaveAttribute('href', '/api/v1/artifacts/inspector-file?download=1');
  const download = page.waitForEvent('download');
  await preview.locator('a[download]').click();
  expect((await download).suggestedFilename()).toBe('sample.png');
  let copied;
  await page.route('**/api/v1/artifacts/inspector-file/copy', (route) => {
    copied = route.request().postDataJSON();
    return route.fulfill({json: {ok: true}});
  });
  const replies = ['other-pc', '/workspace/copied.png'];
  const answer = (dialog) => dialog.accept(replies.shift());
  page.on('dialog', answer);
  await preview.getByRole('button', {name: '复制到其他主机', exact: true}).click();
  await expect.poll(() => copied).toEqual({host_id: 'other-pc', path: '/workspace/copied.png'});
  page.off('dialog', answer);
  await preview.getByRole('button', {name: '引用到对话', exact: true}).click();
  await expect(page.locator('#file-inspector')).toHaveCount(0);
  await expect(page.locator('#work-inspector')).toBeVisible();
  await page.locator('#attached').getByRole('button', {name: 'sample.png', exact: true}).click();
  await expect(preview).toBeVisible();
  await preview.getByRole('button', {name: '关闭文件预览'}).click();
  await expect(page.locator('#work-inspector')).toBeVisible();
});

test('artifact cards stay compact and text documents are escaped in the inspector', async ({page}) => {
  await page.setViewportSize({width: 1440, height: 1000});
  await seed(page);
  await gotoWork(page);
  await expect(page.locator('#artifacts .media-preview')).toHaveCount(0);
  await page.locator('#artifacts [data-file-chip="inspector-text"]').click();
  await expect(page.getByTestId('document-preview')).toHaveText(doc);
  expect(await page.evaluate(() => window.previewExecuted)).toBeUndefined();
  await expect(page.locator('#file-inspector iframe')).toHaveCount(0);
});

for (const width of [1440, 390]) test('inspector images open centered and return to the inspector at ' + width + 'px', async ({page}) => {
  await page.setViewportSize({width, height: 900});
  await seed(page);
  const imageData = Buffer.from(await page.evaluate(() => {
    const canvas = document.createElement('canvas');
    canvas.width = 1200; canvas.height = 800;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = 'steelblue'; ctx.fillRect(0, 0, 1200, 800);
    return canvas.toDataURL('image/png').split(',')[1];
  }), 'base64');
  await page.route('**/api/v1/artifacts/inspector-file?download=1', (route) => route.fulfill({
    contentType: 'image/png', body: imageData,
  }));
  await page.locator('.msg-media [data-file-chip="inspector-file"]').click();
  const preview = page.locator('#file-inspector');
  const image = preview.getByRole('button', {name: '放大图片 sample.png'});
  await expect.poll(() => preview.locator('.media-img').evaluate((el) => el.naturalWidth)).toBe(1200);
  const thumbnail = await preview.locator('.media-img').boundingBox();
  for (const close of ['escape', 'button', 'backdrop']) {
    if (close === 'button') await page.keyboard.press('Enter');
    else await image.click();
    const lightbox = page.getByRole('dialog', {name: '图片预览 sample.png', exact: true});
    await expect(lightbox).toBeVisible();
    await expect.poll(() => lightbox.locator('img').evaluate((el) => el.naturalWidth)).toBe(1200);
    const box = await lightbox.boundingBox();
    expect(Math.abs(box.x + box.width / 2 - width / 2)).toBeLessThan(2);
    expect(Math.abs(box.y + box.height / 2 - 450)).toBeLessThan(2);
    expect(box.width).toBeGreaterThan(thumbnail.width);
    expect(box.width).toBeLessThanOrEqual(width);
    expect(box.height).toBeLessThanOrEqual(900);
    if (close === 'escape') await page.keyboard.press('Escape');
    if (close === 'button') await lightbox.getByRole('button', {name: '关闭图片预览'}).click();
    if (close === 'backdrop') await page.mouse.click(1, 1);
    await expect(lightbox).toHaveCount(0);
    await expect(preview).toBeVisible();
    await expect(image).toBeFocused();
  }
  await preview.getByRole('button', {name: '关闭文件预览'}).click();
  await expect(preview).toHaveCount(0);
});

test('mobile file preview is a right drawer with Escape and focus restoration', async ({page}) => {
  await page.setViewportSize({width: 390, height: 844});
  await seed(page);
  const chip = page.locator('.msg-media [data-file-chip="inspector-file"]');
  await chip.click();
  const drawer = page.locator('#file-preview-drawer');
  await expect(drawer).toBeVisible();
  const box = await drawer.boundingBox();
  expect(Math.round(box.x + box.width)).toBe(390);
  expect(box.y).toBe(0);
  await page.keyboard.press('Escape');
  await expect(drawer).toHaveCount(0);
  await expect(chip).toBeFocused();
  await expect(page.locator('#work-inspector')).toBeHidden();
});

test('lists hide probe commands and checkpoints, proposal details precede approval', async ({page}) => {
  await page.setViewportSize({width: 1440, height: 1000});
  let revision = {};
  await seed(page, () => revision);
  await gotoWork(page);
  await expect(page.locator('#work-calendar')).not.toContainText('https://private.test');
  await expect(page.locator('#work-calendar')).not.toContainText('DETAIL END');
  await openWorkDetail(page,'Compact work');
  await expect(page.locator('#work-calendar-detail')).toContainText('DETAIL END');
  await page.keyboard.press('Escape');
  await openCalendarDetail(page,'Long detail','routine');
  const routine = page.locator('#work-calendar-detail .routine');
  const summary = routine.locator('p.line-clamp-2');
  const dimensions = await summary.evaluate((el) => ({height: el.clientHeight, scroll: el.scrollHeight}));
  expect(dimensions.height).toBeLessThan(dimensions.scroll);
  await routine.locator('summary').click();
  await expect(routine.locator('details p').first()).toHaveText(long);
  await page.keyboard.press('Escape');
  let approved = false;
  await page.route('**/api/v1/bot-proposals/compact-proposal/approve', (route) => {
    approved = true;
    expect(route.request().postDataJSON()).toEqual({digest: 'digest-a'});
    return route.fulfill({json: {ok: true}});
  });
  await expect(page.locator('[data-bot-proposal-card]')).not.toContainText('DETAIL END');
  await page.locator('[data-bot-proposal-card]').getByRole('button').click();
  await expect(page.getByTestId('proposal-full-instructions')).toContainText(long);
  revision = {instructions: 'Unreviewed replacement', approval_digest: 'digest-b', name: 'Main changed'};
  await page.locator('#refresh').dispatchEvent('click');
  await expect(page.locator('[data-bot-proposal-card]')).toHaveAttribute('data-proposed-name', 'Main changed');
  await expect(page.getByTestId('proposal-full-instructions')).toContainText(long);
  expect(approved).toBe(false);
  await page.locator('#bot-proposal-review').getByRole('button', {name: '批准当前版本'}).click();
  expect(approved).toBe(true);
  await page.locator('[data-view="hosts"]').click();
  const card = page.locator('.exec-grid .panel').first();
  await expect(card.locator('p').first()).toContainText('2.1.310');
  await expect(card.locator('details p').filter({hasText: 'https://private.test'})).toBeHidden();
  await card.locator('summary').click();
  await expect(card.locator('details p').filter({hasText: 'https://private.test'})).toBeVisible();
});
