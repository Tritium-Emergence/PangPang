import {test, expect} from '@playwright/test';
import {login, snapshot, openCalendarDetail} from './_studio.mjs';

test('project choices persist through the real API and appear in work details', async ({page}, info) => {
  await login(page);
  await page.locator('#new-project').click();
  const dialog = page.locator('#project-dialog');
  const title = 'Execution options ' + info.project.name + ' ' + Date.now();
  await dialog.locator('input[required]').first().fill(title);
  await dialog.getByRole('combobox', {name:'协作方式', exact:true}).selectOption('T4');
  await dialog.getByLabel('启用 Lean 形式化能力（可选）', {exact:false}).check();
  await dialog.getByText('协作者、知识与预算', {exact:true}).click();
  await dialog.getByLabel('Token 软上限', {exact:true}).fill('25000');
  await dialog.getByLabel('总时限（分钟）', {exact:true}).fill('30');
  await dialog.getByLabel('项目探索／委派总上限', {exact:true}).fill('3');
  await dialog.getByRole('button', {name:'创建项目',exact:true}).click();
  await expect(dialog).toHaveCount(0);
  const project = (await snapshot(page)).projects.find((p) => p.title === title);
  expect(project.execution.template_id).toBe('T4');
  expect(project.execution.lean_enabled).toBe(true);
  expect(project.execution.budget).toEqual({time_limit_s:1800,token_limit:25000,max_branches:3,max_parallel_tasks:null});
  await page.locator('[data-view="work"]').click();
  const detail = await openCalendarDetail(page, title, 'project');
  await expect(detail.locator('[data-execution-details]')).toContainText('多路探索');
  await expect(detail.locator('[data-execution-details]')).toContainText('尚无计量记录');
  await expect(detail.locator('[data-execution-details]')).toContainText('25,000');
  await page.screenshot({path:info.outputPath('execution-details.png'), fullPage:true});
});

test('project execution form fits narrow screens and Lean remains optional', async ({page}, info) => {
  await page.setViewportSize({width:390,height:844});
  await login(page);
  if(await page.locator('#nav-toggle').isVisible()) await page.locator('#nav-toggle').click();
  await page.locator('#new-project').click();
  const dialog = page.locator('#project-dialog');
  await expect(dialog.getByLabel('启用 Lean 形式化能力（可选）', {exact:false})).not.toBeChecked();
  await dialog.getByText('协作者、知识与预算', {exact:true}).click();
  await dialog.getByRole('button', {name:'添加协作者',exact:false}).click();
  for (const width of [320,390,1024]) {
    await page.setViewportSize({width,height:844});
    expect(await dialog.evaluate((node) => node.scrollWidth <= node.clientWidth + 1)).toBe(true);
    const rect = await dialog.boundingBox();
    expect(rect.x).toBeGreaterThanOrEqual(0);
    expect(rect.x + rect.width).toBeLessThanOrEqual(width);
    // The dialog clips a long form until scrolled; the underlying chat footer
    // must neither cover nor intercept its final controls at narrow widths.
    const lean = dialog.getByLabel('启用 Lean 形式化能力（可选）', {exact:false});
    await lean.check();
    await expect(lean).toBeChecked();
    await lean.uncheck();
    const cancel = dialog.getByRole('button', {name:'取消',exact:true});
    await cancel.click({trial:true});
    const bottom = await cancel.boundingBox();
    expect(bottom.y).toBeGreaterThanOrEqual(0);
    expect(bottom.y + bottom.height).toBeLessThanOrEqual(844);
    if (width === 390) await page.screenshot({path:info.outputPath('execution-form-mobile.png'), fullPage:true});
  }
  await dialog.getByRole('button', {name:'取消',exact:true}).click();
  await expect(dialog).toHaveCount(0);
});

test('removing a project member removes its collaborator card before submission', async ({page}) => {
  await login(page);
  await page.locator('#new-project').click();
  const dialog=page.locator('#project-dialog');
  await dialog.getByRole('checkbox',{name:'文字编辑',exact:true}).check();
  await dialog.getByText('协作者、知识与预算',{exact:true}).click();
  await dialog.getByRole('button',{name:'添加协作者',exact:false}).click();
  const chooser=dialog.getByRole('combobox',{name:'伙伴',exact:true});
  const other=await chooser.locator('option',{hasText:'文字编辑'}).getAttribute('value');
  await chooser.selectOption(other);
  await dialog.getByRole('checkbox',{name:'文字编辑',exact:true}).uncheck();
  await expect(dialog.getByRole('button',{name:'移除',exact:true})).toHaveCount(0);
  await dialog.getByRole('button',{name:'取消',exact:true}).click();
});
