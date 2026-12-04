import {test, expect} from '@playwright/test';
import {login, gotoWork} from './_studio.mjs';
import {project} from './_parity.mjs';

test('calendar cards open the existing room and target dates can be changed and cleared there', async ({page}) => {
  await page.clock.install({time: new Date('2026-12-03T17:30:00Z')});
  let targetDate = '2026-12-04';
  await project(page, (s) => {
    s.projects = [{id: 'calendar-project', title: 'Calendar project', owner_bot_id: 'bot-main', member_bot_ids: ['bot-main'], room_work_id: 'calendar-room', target_date: targetDate}];
    s.work.push({id: 'calendar-room', owner_bot_id: 'bot-main', kind: 'conversation', room: true, status: 'active', attention: 'settled', project_id: 'calendar-project'});
  });
  await page.route('**/api/v1/projects/calendar-project/messages', (route) => route.fulfill({json: []}));
  await page.route('**/api/v1/projects/calendar-project/target-date', (route) => {
    targetDate = route.request().postDataJSON().target_date;
    return route.fulfill({json: {id: 'calendar-project', target_date: targetDate}});
  });
  await login(page);
  await gotoWork(page);
  await expect(page.locator('[data-calendar-day]')).toHaveCount(28);
  await expect(page.locator('[data-calendar-day][data-today="true"]')).toHaveAttribute('data-calendar-day', '2026-12-04');
  const card = page.locator('[data-calendar-project="calendar-project"]');
  await expect(card).toContainText('进行中');
  await card.click();
  await expect(page.locator('#project-target-date')).toBeVisible();
  await expect(page.locator('#project-target-date input')).toHaveValue('2026-12-04');
  await page.locator('#project-target-date input').fill('2026-12-07');
  await expect(page.locator('#project-target-date input')).toHaveValue('2026-12-07');
  await gotoWork(page);
  await expect(page.locator('[data-calendar-day="2026-12-07"] [data-calendar-project="calendar-project"]')).toBeVisible();
  await card.click();
  await page.locator('#project-target-date').getByRole('button', {name: '清除', exact: true}).click();
  await expect(page.locator('#project-target-date input')).toHaveValue('');
  await gotoWork(page);
  await expect(card).toHaveCount(0);
});
