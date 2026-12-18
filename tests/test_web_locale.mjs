import {test} from 'node:test';
import assert from 'node:assert/strict';
import i18next from 'i18next';
import en from '../web-src/i18n/en-US.ts';
import zh from '../web-src/i18n/zh-CN.ts';

function catalog(obj, locale) {
  const keys = new Map();
  const categories = new Intl.PluralRules(locale).resolvedOptions().pluralCategories;
  function visit(section, prefix) {
    for (const [name, value] of Object.entries(section)) {
      if (typeof value !== 'string') { visit(value, prefix + name + '.'); continue; }
      const key = prefix + name.replace(/_(one|other)$/, '');
      assert.ok(value.trim(), key);
      const slots = [...value.matchAll(/{{\s*([^{} ]+)\s*}}/g)].map(m => m[1]).sort();
      if (keys.has(key)) assert.deepEqual(slots, keys.get(key), key);
      keys.set(key, slots);
      if (key !== prefix + name) {
        const base = name.replace(/_(one|other)$/, '');
        for (const form of categories) assert.ok(section[base + '_' + form], locale + ' ' + key + ' ' + form);
      }
    }
  }
  visit(obj, '');
  return keys;
}

test('Chinese and English labels share semantic keys, interpolation and locale-specific plural forms', () => {
  assert.deepEqual(catalog(en, 'en-US'), catalog(zh, 'zh-CN'));
  for (const labels of [en, zh]) {
    assert.equal(new Set(Object.values(labels.attention)).size, 6);
    assert.notEqual(labels.attention.settled, labels.capabilityState.ready);
  }
});

test('calendar counts and fallback preserve the date and number', async () => {
  const i = i18next.createInstance();
  await i.init({resources: {'zh-CN': {translation: zh}, 'en-US': {translation: en}}, lng:'zh-CN', fallbackLng:'en-US'});
  const show = (lng, count) => i.t('calendar.showDay', {lng, count, date:'2026-12-18'});
  assert.equal(show('zh-CN', 1), '2026-12-18，查看 1 项日程');
  assert.equal(show('zh-CN', 2), '2026-12-18，查看 2 项日程');
  assert.equal(show('en-US', 1), '2026-12-18, show 1 item');
  assert.equal(show('en-US', 0), '2026-12-18, show 0 items');
  assert.equal(show('fr-FR', 2), '2026-12-18, show 2 items');
});
