import {defineConfig} from '@playwright/test';
// Two fixtures (tests/browser_fixture.py <scenario> <port>): `onboarding` keeps the
// original first-run flow verbatim; `studio` is a configured, pre-seeded coordinator
// for the studio behavior contracts. UTF-8 is forced so the fixture subprocess never
// mis-decodes Chinese payloads on a cp936 host.
const env = {PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8'};
const python = process.env.PANGPANG_TEST_PYTHON || 'python';
const fixture = (scenario,port) => '"'+python+'" tests/browser_fixture.py '+scenario+' '+port;
const base = {screenshot: 'only-on-failure', trace: 'retain-on-failure'};
export default defineConfig({
  testDir: './tests/browser', workers: 1, timeout: 60000,
  reporter: [['list'], ['html', {open: 'never'}]],
  webServer: [
    {command: fixture('catalog-window',8794), url: 'http://127.0.0.1:8794/', timeout: 60000, reuseExistingServer: false, env},
    {command: fixture('calendar',8795), url: 'http://127.0.0.1:8795/', timeout: 60000, reuseExistingServer: false, env},
    {command: fixture('onboarding',8799), url: 'http://127.0.0.1:8799/', timeout: 60000, reuseExistingServer: false, env},
    {command: fixture('studio',8798), url: 'http://127.0.0.1:8798/', timeout: 60000, reuseExistingServer: false, env},
    {command: fixture('correction',8797), url: 'http://127.0.0.1:8797/', timeout: 60000, reuseExistingServer: false, env},
    {command: fixture('activity',8796), url: 'http://127.0.0.1:8796/', timeout: 60000, reuseExistingServer: false, env},
  ],
  projects: [
    {name: 'calendar', testMatch: /calendar-unified\.spec\.mjs/, use: {...base, baseURL: 'http://127.0.0.1:8795'}},
    {name: 'onboarding', testMatch: /onboarding\.spec\.mjs/, use: {...base, baseURL: 'http://127.0.0.1:8799'}},
    {name: 'studio', testMatch: /studio-.*\.spec\.mjs/, use: {...base, baseURL: 'http://127.0.0.1:8798'}},
    {name: 'correction', testMatch: /correction-.*\.spec\.mjs/, use: {...base, baseURL: 'http://127.0.0.1:8797'}},
    {name: 'activity', testMatch: /activity\.spec\.mjs/, use: {...base, baseURL: 'http://127.0.0.1:8796'}},
...(process.env.P21_WEBKIT ? [{name: 'webkit-calendar', testMatch: /calendar-unified\.spec\.mjs/, use: {...base, browserName: 'webkit', isMobile: true, hasTouch: true, baseURL: 'http://127.0.0.1:8795'}}, {name: 'webkit-mobile', testMatch: /studio-(?:upgrade-entry|execution-options|trusted-state|file-inspector|mobile(?:-overflow)?|parity-(?:mobile|boundaries))\.spec\.mjs/, use: {...base, browserName: 'webkit', isMobile: true, hasTouch: true, baseURL: 'http://127.0.0.1:8798'}}]: []),
  ],
});
