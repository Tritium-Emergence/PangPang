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
    s.hosts = [{id: 'local', name: 'My laptop', transport: 'local'},
      ...['other-pc','disabled','revoked','offline'].map(id=>({id,transport:'connector',os:'linux'}))];
    s.devices = s.hosts.slice(1).map(({id})=>({id,online:id!=='offline',revoked:id==='revoked',allow_file_receive:id!=='disabled'}));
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
  const chat = page.getByTestId('chat-log');
  const geometry = () => chat.evaluate(el => [el.clientWidth, el.scrollTop]);
  const before = await geometry();
  await chip.click();
  const preview = page.locator('#file-inspector');
  await expect(preview).toBeVisible();
  await expect(preview).toContainText('sample.png');
  expect(await geometry()).toEqual(before);
  await expect(preview).toContainText('My laptop');
  await expect(preview).toContainText(PNG.length + ' B');
  await expect(preview.locator('img')).toBeVisible();
  await expect(preview.locator('a[download]')).toHaveAttribute('href', '/api/v1/artifacts/inspector-file?download=1');
  const download = page.waitForEvent('download');
  await preview.locator('a[download]').click();
  expect((await download).suggestedFilename()).toBe('sample.png');
  const copies = [];
  await page.route('**/api/v1/artifacts/inspector-file/copy', (route) => {
    const request = route.request().postDataJSON();
    copies.push(request);
    if (copies.length === 1) return route.fulfill({status:409,json:{code:'file_exists'}});
    return route.fulfill({json: {id:'copied',source:file.id,...request}});
  });
  const open = preview.getByRole('button', {name: '复制到其他主机', exact: true});
  await open.click();
  const form = page.locator('#action-review');
  await expect(form.locator('option')).toHaveCount(2);
  await form.locator('select').selectOption('other-pc');
  for (const invalid of ['relative','/workspace/../leak','/folder/']) {
    await form.locator('input').fill(invalid);
    await expect(form.getByText('核对信息')).toBeDisabled();
  }
  await form.getByText('取消').click();
  expect(copies).toEqual([]);
  await open.click();
  await form.locator('select').selectOption('other-pc');
  await form.locator('input').fill('/workspace/copied.png');
  await form.getByText('核对信息').click();
  expect(copies).toEqual([]);
  await form.getByText('确认提交').click();
  await expect(form.getByRole('alert')).toBeVisible();
  await expect(form.locator('input')).toHaveValue('/workspace/copied.png');
  await form.locator('input').fill('/workspace/new.png');
  await form.getByText('核对信息').click();
  await form.getByText('确认提交').click();
  await expect(form).toHaveCount(0);
  expect(copies).toEqual([{host_id:'other-pc',path:'/workspace/copied.png'},{host_id:'other-pc',path:'/workspace/new.png'}]);
  await preview.getByRole('button', {name: '引用到对话', exact: true}).click();
  await expect(page.locator('#file-inspector')).toHaveCount(0);
  await expect(page.locator('#work-inspector')).toBeVisible();
  await page.locator('#attached').getByRole('button', {name: 'sample.png', exact: true}).click();
  await expect(preview).toBeVisible();
  await preview.getByRole('button', {name: '关闭文件预览'}).click();
  await expect(page.locator('#work-inspector')).toBeVisible();
  expect(await geometry()).toEqual(before);
});

test('a mismatched copy receipt cannot confirm a write or silently retry on mobile', async ({page}) => {
  await page.setViewportSize({width:320,height:568});
  await seed(page);
  let copies = 0;
  await page.route('**/api/v1/artifacts/inspector-file/copy', r => {
    copies++;
    return r.fulfill({json:{id:'copied',host_id:'wrong-host',source:file.id,path:'/file.png'}});
  });
  await page.locator('.msg-media [data-file-chip="inspector-file"]').click();
  const button = page.locator('#file-inspector').getByText('复制到其他主机');
  await button.click();
  const modal = page.locator('#action-review');
  await modal.locator('select').selectOption('other-pc');
  await modal.locator('input').fill('/file.png');
  await modal.getByText('核对信息').click();
  await modal.getByText('确认提交').click();
  await expect(modal.getByRole('alert')).toContainText('尚未确认');
  await expect(modal.getByText('确认提交')).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(button).toBeFocused();
  expect(copies).toBe(1);
});

test('source is inert and bounded, unreadable content retains download', async ({page}) => {
  await seed(page);
  const svg = '<svg onload="window.previewExecuted=true"><script>alert(1)</script></svg>';
  for (const [name,body] of [['shape.svg',svg],['notes.py','print("ok")'],['bad.jsonl',Buffer.from([0xff])],
    ['binary.txt',Buffer.from([65,0,66])],['oversize.log','x'.repeat(256*1024+1)]]) {
    await page.route('**/api/v1/artifacts/inspector-text', r=>r.fulfill({json:{...textFile,name,path:'/workspace/'+name}}));
    await page.route('**/api/v1/artifacts/inspector-text?download=1', r=>r.fulfill({body,contentType:'application/octet-stream'}));
    await page.locator('.msg-media [data-file-chip="inspector-text"]').click();
    const panel = page.locator('#file-inspector');
    await expect(panel.locator('a[download]')).toHaveAttribute('download',name);
    if(name==='shape.svg' || name==='notes.py') await expect(panel.getByTestId('document-preview')).toHaveText(body);
    else {
      await expect(panel).toContainText(/下载后查看|下载查看/);
      await expect(panel.getByTestId('document-preview')).toHaveCount(0);
    }
    await expect(panel.locator('svg,iframe,script,object,img')).toHaveCount(0);
    expect(await page.evaluate(()=>window.previewExecuted)).toBeUndefined();
    await panel.getByRole('button',{name:'关闭文件预览'}).click();
  }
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
  await page.locator('[data-work-tab="calendar"]').click();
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

test('collapsed sections read nothing, then each page requests only the next ten tasks', async ({page}) => {
  await page.setViewportSize({width:1400,height:900});
  await project(page, s => {
    s.work = [{id:'page-work',owner_bot_id:'bot-main',kind:'conversation',status:'active',goal:'Paged records'}];
    s.tasks = Array.from({length:21},(_,i)=>({id:'record-'+i,work_id:'page-work',status:'succeeded',prompt:'Example '+i}));
  });
  await routeArtifacts(page,[file]);
  const ids = [];
  let artifactReads=0;
  page.on('request', r=>{
    const url = new URL(r.url());
    if(url.pathname==='/api/v1/artifacts') artifactReads++;
    if(url.pathname.startsWith('/api/v1/tasks/record-')) ids.push(url.pathname.split('/').pop());
  });
  await login(page);
  await page.locator('[data-view="work"]').click();
  await expect(page.locator('#work-view')).toBeVisible();
  const detail=await openWorkDetail(page,'Paged records');
  const section=detail.locator('details').filter({has:page.locator('summary',{hasText:'执行与协作记录'})}).last();
  await expect(section).toBeVisible();
  expect(artifactReads).toBe(0);
  expect(ids).toHaveLength(0);
  await section.locator('summary').first().click();
  await expect(section.locator('.task')).toHaveCount(10);
  expect(ids).toHaveLength(10);
  await section.getByText('更多执行记录').click();
  await expect(section.locator('.task')).toHaveCount(20);
  expect(ids).toHaveLength(20);
  await section.getByText('更多执行记录').click();
  await expect(section.locator('.task')).toHaveCount(21);
  expect(ids).toHaveLength(21);
  expect(new Set(ids).size).toBe(21);
  await page.keyboard.press('Escape');
  await page.locator('[data-work-tab="history"]').click();
  await page.locator('.work-secondary > summary').filter({hasText:'交付与文件'}).click();
  await expect(page.locator('#artifacts .artifact-card')).toHaveCount(1);
  expect(artifactReads).toBe(1);
});

test('past projects are discoverable without changing their status or hiding the full title', async ({page}) => {
  await page.setViewportSize({width:1440,height:900});
  const title = '长期项目'.repeat(30);
  await project(page,s=>{
    s.projects=['暂停','完成','归档','进行中'].map((status,i)=>({id:'rail-'+i,title:i===2?title:'Project '+i,status,owner_bot_id:'bot-main'}));
  });
  let writes=0;
  page.on('request',r=>{if(r.method()==='POST' && r.url().includes('/projects/'))writes++;});
  await login(page);
  const rail = page.locator('#projects-grid');
  await expect(rail.locator('[data-project-status]')).toHaveText(['进行中','暂停']);
  const archive=rail.locator('#past-projects');
  await expect(archive.getByTitle(title)).not.toBeVisible();
  await archive.locator('summary').click();
  await expect(archive.getByTitle(title)).toBeVisible();
  await expect(archive.locator('button')).toHaveCount(2);
  expect(await rail.evaluate(el=>el.scrollWidth<=el.clientWidth+1)).toBeTruthy();
  expect(writes).toBe(0);
});

test('mov and m4a download, and pdf follows the browser viewer', async ({page}) => {
  const arts = [
    {id: 'clip-mov', name: 'clip.mov', path: '/workspace/clip.mov', size: 80},
    {id: 'voice-m4a', name: 'voice.m4a', path: '/workspace/voice.m4a', size: 80},
    {id: 'notes-pdf', name: 'notes.pdf', path: '/workspace/notes.pdf', size: 80},
  ];
  await project(page, (s) => { s.artifacts = arts; s.tasks = []; }, [{
    id: 'media-msg', created: 1, bot_id: 'bot-main', from: 'user', kind: 'user', content: '媒体',
    artifact_refs: arts.map((row) => row.id),
  }]);
  await routeArtifacts(page, arts);
  await page.route('**/api/v1/artifacts/*?download=1', (route) => route.fulfill({
    contentType: 'application/octet-stream', body: '%PDF-1.4',
  }));
  await login(page);
  const preview = page.locator('#file-inspector');
  for (const row of arts.slice(0, 2)) {
    await page.locator('.msg-media [data-file-chip="' + row.id + '"]').click();
    await expect(preview.locator('video,audio')).toHaveCount(0);
    await expect(preview).toContainText('请下载查看');
    await expect(preview.locator('a[download]')).toHaveAttribute('download', row.name);
    await preview.getByRole('button', {name: '关闭文件预览'}).click();
  }
  const pdfEnabled = await page.evaluate(() => navigator.pdfViewerEnabled === true);
  await page.locator('.msg-media [data-file-chip="notes-pdf"]').click();
  if (pdfEnabled) {
    await expect(preview.locator('object.media-pdf')).toBeVisible();
    await expect(preview.locator('object.media-pdf')).toHaveAttribute('type', 'application/pdf');
  } else {
    await expect(preview.locator('object,iframe,video,audio')).toHaveCount(0);
    await expect(preview).toContainText('请下载查看');
  }
  await expect(preview.locator('a[download]')).toHaveAttribute('download', 'notes.pdf');
});
