import {test, expect} from '@playwright/test';
import {login, gotoWork, snapshot, openCalendarDetail} from './_studio.mjs';

test('routine approval shows authority truth (write off by default, never 只读) in the shared detail', async ({page}) => {
  await login(page);

  await gotoWork(page);
  const pending = (await snapshot(page)).routines.find(r => r.approval_state === 'pending');
  if (!pending) { test.info().annotations.push({type: 'note', description: 'no pending routine on shared server — authority/approve already exercised'}); return; }
  await openCalendarDetail(page,pending.title||pending.instruction.slice(0,100),'routine');
  const card=page.locator('#work-calendar-detail .routine');
  await expect(card.locator('input[type="checkbox"]').first()).not.toBeChecked();
  await expect(card).toContainText('默认不预授写入');
  await expect(card).not.toContainText('只读');

  // Approving without ticking the box sends grant_write=false for THIS routine.
  const [req] = await Promise.all([
    page.waitForRequest(r => r.url().includes('/routines/' + pending.id + '/approve') && r.method() === 'POST'),
    card.getByRole('button', {name: '批准并启用'}).click(),
  ]);
  expect(req.postDataJSON().authority.grant_write).toBe(false);
  await expect.poll(async () => (await snapshot(page)).routines.find(r => r.id === pending.id)?.approval_state,
    {timeout: 15000}).toBe('approved');
});
