import assert from 'node:assert/strict';
import test from 'node:test';
import fs from 'node:fs';

const read = (p) => fs.readFileSync(p, 'utf8');
import {api, ApiError, InvalidResponse} from '../web-src/api.ts';
const setup = read('web-src/components/Setup.tsx');
const zh = read('web-src/i18n/zh-CN.ts');
const en = read('web-src/i18n/en-US.ts');

// First-run model setup is where a wrong key/endpoint is decided. A raw code in the
// dialog ("model_auth_failed") is not actionable; friendlyError maps errors.<code>
// to a localized sentence with the code appended for inspectability.
test('advice stays separate from the error code and HTTP status', async (ctx) => {
  ctx.mock.method(globalThis, 'fetch', async () => Response.json(
    {code: 'model_auth_failed', advice: '  diagnostic only  '}, {status: 409}));
  await assert.rejects(api('setup/model'), error => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.code, 'model_auth_failed');
    assert.equal(error.message, error.code);
    assert.equal(error.status, 409);
    assert.equal(error.advice, 'diagnostic only');
    return true;
  });
});

test('unreadable rejections preserve status, empty success remains unconfirmed', async (ctx) => {
  const stub = ctx.mock.method(globalThis, 'fetch', async () => new Response('expired', {status: 401}));
  await assert.rejects(api('snapshot'), error => error instanceof ApiError && error.status === 401);
  stub.mock.mockImplementation(async () => new Response(null, {status: 204}));
  await assert.rejects(api('test', {}), InvalidResponse);
});

test('model setup failures surface localized hints, not raw codes', () => {
  assert.ok(setup.includes('friendlyError(err)'), 'SettingsDialog must map setup errors through friendlyError');
});

test('setup probe error codes have i18n entries in both locales', () => {
  const codes = [
    'model_endpoint_and_name_required', 'choose_key_or_no_auth',
    'endpoint_requires_https_or_loopback', 'new_endpoint_requires_credential_choice',
    'model_endpoint_requires_https_or_loopback', 'model_endpoint_must_not_contain_credentials',
    'model_credential_missing', 'model_tool_call_unverified', 'model_tool_arguments_unverified',
    'model_vision_unverified', 'model_request_failed', 'model_rate_limited',
    'model_timeout', 'model_auth_failed',
  ];
  for (const c of codes) {
    assert.ok(zh.includes(c + ':'), 'zh-CN missing errors.' + c);
    assert.ok(en.includes(c + ':'), 'en-US missing errors.' + c);
  }
});
